"""Pierwsze uruchomienie: istniejący config, praca z serwerem i ustawienia okna.

Ekrany działają tylko w trybie lokalnym. `okno.toml` leży obok `podmioty.toml` i opisuje ten komputer, nie firmę.
Config firmy program czyta, ale nigdy go nie zapisuje.
"""

from __future__ import annotations

import json
import os
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from starlette.background import BackgroundTask
from starlette.datastructures import FormData

from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import (
    NAZWY_OPODATKOWANIA,
    OpodatkowanieNowejFirmy,
    StatusCit,
    ZaliczkiCit,
    ZalozFirme,
)
from eliczydlo.moduly.rdzen.operacje import (
    NAZWY_FORMY,
    NAZWY_KSIEG,
    NAZWY_STATUS_CIT,
    NAZWY_VAT,
    NAZWY_ZALICZKI_CIT,
)
from eliczydlo.okno_plik import BladOkna, motyw_zapisany, wczytaj_skroty
from eliczydlo.operacje.wejscie_danych import FormyDaty, co_dalej_daty, data_z_tekstu
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.firma import DOPUSZCZALNE, Forma, Ksiega, StatusVat
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.firmy import firmy
from eliczydlo.strona.odmowy import status_formularza, strona_odmowy
from eliczydlo.strona.przeklad import komunikat_z_odmowy
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import csrf_tokenu, tozsamosc, zmien_firme
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Brak, Czynnosc, Komunikat, Pole, RodzajPola, Ton

PLIK_OKNA = "okno.toml"
# Kod wyjścia strony po zapisie: ramka wraca do wyboru programu i czyta ustawienia od nowa
KOD_PO_ZAPISIE = 21
TRYBY_OKNA = ("lokalny", "serwer")
WIDOKI_OKNA = ("okno", "przegladarka")
SZABLON_START = "pierwsze_uruchomienie.html"
SZABLON_USTAWIEN = "ustawienia_okna.html"
ZAPISANO = Komunikat(
    ton=Ton.ZWYKLY,
    co_sie_stalo="Ustawienia zapisane.",
    co_dalej="Program wraca do wyboru programu i otwiera się z nowymi ustawieniami.",
)
# Pola kopii z configu tylko się wypełniają. Zapis czeka na „Zapisz ustawienia”, więc komunikat mówi, że nic nie zapisano
WYPELNIONO_Z_CONFIGU = Komunikat(
    ton=Ton.ZWYKLY,
    co_sie_stalo="Pola kopii wypełniono z configu. Nic nie zapisano.",
    co_dalej="Sprawdź pola kopii i wybierz „Zapisz ustawienia”, żeby zapisać pracę z serwerem.",
)
# Formularz pracy z serwerem wysyła na ten adres przyciskiem wypełnienia kopii z configu; tak samo jak przelicz nowej firmy
PO_KONFIGU_SERWERA = "/pierwsze-uruchomienie/serwer/z-configu"
# Gdy nowa firma ma moduły, których program jeszcze nie prowadzi, firmę zakłada dotychczasowy program, więc ramka dostaje kod 22
KOD_DOTYCHCZASOWEGO = 22
NAZWA_DALEJ = "dalej.json"

KOMUNIKAT_DOTYCHCZASOWEGO = Komunikat(
    ton=Ton.ZWYKLY,
    co_sie_stalo="Otwieram dotychczasowy program, w którym zakładasz firmę.",
    co_dalej="Firmę załóż w dotychczasowym programie.",
)
# Formularz nowej firmy nie ma wartości domyślnych poza katalogiem: forma, opodatkowanie, VAT i data wybiera użytkownik
_WYBORY_FORMY: tuple[tuple[str, str], ...] = tuple((forma.name, etykieta) for forma, etykieta in NAZWY_FORMY)
_WYBORY_OPODATKOWANIA: tuple[tuple[str, str], ...] = tuple(
    (opodatkowanie.name, etykieta) for opodatkowanie, etykieta in NAZWY_OPODATKOWANIA
)
_WYBORY_VAT: tuple[tuple[str, str], ...] = tuple((vat.name, etykieta) for vat, etykieta in NAZWY_VAT)
_WYBORY_KSIEG: tuple[tuple[str, str], ...] = tuple((ksiega.name, etykieta) for ksiega, etykieta in NAZWY_KSIEG)
# Adres, pod który zmiana formy albo opodatkowania odświeża pola zależne od wyboru (mechanizm odswieza + przelicz)
PRZELICZ_NOWEJ = "/pierwsze-uruchomienie/nowa/przelicz"
_KSIEGI: Mapping[str, Ksiega] = {ksiega.name: ksiega for ksiega in Ksiega}
_WYBORY_STATUS_CIT: tuple[tuple[str, str], ...] = tuple((s.name, e) for s, e in NAZWY_STATUS_CIT)
_STATUSY_CIT: Mapping[str, StatusCit] = {s.name: s for s in StatusCit}
_WYBORY_ZALICZEK_CIT: tuple[tuple[str, str], ...] = tuple((z.name, e) for z, e in NAZWY_ZALICZKI_CIT)
_ZALICZKI_CIT: Mapping[str, ZaliczkiCit] = {z.name: z for z in ZaliczkiCit}
_FORMY: Mapping[str, Forma] = {forma.name: forma for forma in Forma}
_OPODATKOWANIA: Mapping[str, OpodatkowanieNowejFirmy] = {wybor.name: wybor for wybor in OpodatkowanieNowejFirmy}
_STATUSY_VAT: Mapping[str, StatusVat] = {vat.name: vat for vat in StatusVat}


@dataclass(frozen=True, slots=True)
class KopiaPliku:
    """Kopia księgi na tym komputerze: sekcja `[okno.kopia]`, a w formularzu pola o tych samych nazwach.

    Wyjątek to katalog: formularz nowej firmy ma pole `katalog`, więc katalog kopii nazywa się `katalog_kopii`.
    """

    ssh: str
    host: str
    polecenie: str
    katalog: str

    def brakujace(self) -> tuple[str, ...]:
        """Nazwy pól bez wartości. Kopia jest albo cała, albo wcale."""
        pola = (("ssh", self.ssh), ("host", self.host), ("polecenie", self.polecenie), ("katalog", self.katalog))
        return tuple(nazwa for nazwa, wartosc in pola if not wartosc)


@dataclass(frozen=True, slots=True)
class OknoPliku:
    """Zawartość `okno.toml`. `ostatnia` zapisuje strona przy otwarciu firmy, tu tylko zachowuje jej wartość."""

    tryb: str
    widok: str
    adres: str
    ostatnia: str
    kopia: KopiaPliku | None


@dataclass(frozen=True, slots=True)
class NowaFirma:
    """Pola formularza nowej firmy. `braki` to moduły, których nowy program jeszcze nie prowadzi dla tej firmy."""

    nip: str = ""
    nazwa: str = ""
    forma: str = ""
    opodatkowanie: str = ""
    vat: str = ""
    data_rozpoczecia: str = ""
    katalog: str = ""
    braki: tuple[str, ...] = ()
    formy: tuple[tuple[str, str], ...] = _WYBORY_FORMY
    opodatkowania: tuple[tuple[str, str], ...] = _WYBORY_OPODATKOWANIA
    statusy_vat: tuple[tuple[str, str], ...] = _WYBORY_VAT
    ksiega: str = ""
    status_cit: str = ""
    statusy_cit: tuple[tuple[str, str], ...] = _WYBORY_STATUS_CIT
    zaliczki_cit: str = ""
    zaliczki_wybory_cit: tuple[tuple[str, str], ...] = _WYBORY_ZALICZEK_CIT


@dataclass(frozen=True, slots=True)
class EkranStartu:
    komunikat: Komunikat | None
    droga: str
    config: str
    adres: str
    kopia: KopiaPliku
    config_kopii: str = ""
    nowa: NowaFirma = NowaFirma()
    bledy: tuple[tuple[str, str], ...] = ()

    # Pola i czynności podaje widok gotowe, żeby szablon nie porównywał formy ani opodatkowania
    @property
    def powrot(self) -> Czynnosc:
        return Czynnosc("Wróć do listy firm", "/firmy")

    @property
    def pole_config(self) -> Pole:
        pole = Pole("config", "Ścieżka do config.toml", RodzajPola.TEKST, self.config, autouzupelnianie="off")
        return _z_bledem(pole, self.bledy)

    @property
    def pole_config_kopii(self) -> Pole:
        pole = Pole(
            "config_kopii",
            "Config z sekcją [zdalny]",
            RodzajPola.TEKST,
            self.config_kopii,
            podpowiedz="Ścieżka bezwzględna. Z tego configu wypełnią się pola kopii poniżej, a nic nie zostanie zapisane.",
            autouzupelnianie="off",
            identyfikator="config-kopii",
        )
        return _z_bledem(pole, self.bledy)

    @property
    def pole_adres(self) -> Pole:
        return _z_bledem(_pole_adresu(self.adres), self.bledy)

    @property
    def pola_kopii(self) -> tuple[Pole, ...]:
        return tuple(_z_bledem(pole, self.bledy) for pole in _pola_kopii(self.kopia))

    @property
    def pola_nowej_przed(self) -> tuple[Pole, ...]:
        return tuple(_z_bledem(pole, self.bledy) for pole in _pola_nowej(self.nowa)[0])

    @property
    def pola_nowej_po(self) -> tuple[Pole, ...]:
        return tuple(_z_bledem(pole, self.bledy) for pole in _pola_nowej(self.nowa)[1])

    @property
    def pola_nowej(self) -> tuple[Pole, ...]:
        return self.pola_nowej_przed + self.pola_nowej_po

    @property
    def przelicz_nowej(self) -> str:
        return PRZELICZ_NOWEJ

    @property
    def po_konfigu_serwera(self) -> str:
        return PO_KONFIGU_SERWERA

    def wszystkie_pola(self) -> tuple[Pole, ...]:
        return (self.pole_config, self.pole_config_kopii, self.pole_adres, *self.pola_kopii, *self.pola_nowej)


@dataclass(frozen=True, slots=True)
class EkranUstawien:
    komunikat: Komunikat | None
    tryb: str
    widok: str
    adres: str
    kopia: KopiaPliku
    bledy: tuple[tuple[str, str], ...] = ()

    @property
    def pole_tryb(self) -> Pole:
        pole = Pole("tryb", "Praca", RodzajPola.WYBOR, wybory=_WYBORY_PRACY, wybrane=self.tryb)
        return _z_bledem(pole, self.bledy)

    @property
    def pole_widok(self) -> Pole:
        pole = Pole("widok", "Okno", RodzajPola.WYBOR, wybory=_WYBORY_WIDOKU, wybrane=self.widok)
        return _z_bledem(pole, self.bledy)

    @property
    def pole_adres(self) -> Pole:
        return _z_bledem(_pole_adresu(self.adres), self.bledy)

    @property
    def pola_kopii(self) -> tuple[Pole, ...]:
        return tuple(_z_bledem(pole, self.bledy) for pole in _pola_kopii(self.kopia))

    def wszystkie_pola(self) -> tuple[Pole, ...]:
        return (self.pole_tryb, self.pole_widok, self.pole_adres, *self.pola_kopii)


PUSTA_KOPIA = KopiaPliku(ssh="", host="", polecenie="", katalog="")
_WYBORY_PRACY: tuple[tuple[str, str], ...] = (("lokalny", "Na tym komputerze"), ("serwer", "Z serwerem"))
_WYBORY_WIDOKU: tuple[tuple[str, str], ...] = (("okno", "W oknie programu"), ("przegladarka", "W przeglądarce"))


def _klucz(pole: Pole) -> str:
    # Kotwica i błąd idą po identyfikatorze, gdy pole go ma. Katalog kopii go ma, bo katalog firmy
    # miałby tę samą kotwicę.
    return pole.identyfikator or pole.klucz


def _z_bledem(pole: Pole, bledy: tuple[tuple[str, str], ...]) -> Pole:
    blad = dict(bledy).get(_klucz(pole), "")
    return replace(pole, blad=blad) if blad else pole


def _z_odmowy[E: (EkranStartu, EkranUstawien)](ekran: E, pola: tuple[Pole, ...], o: Odmowa) -> E:
    """Błąd pola jak w formularzach operacji: odsyłacz w komunikacie i treść przy polu. Odmowa bez pola na ekranie zostaje w komunikacie."""
    wybrane = tuple(pole for pole in pola if _klucz(pole) == o.pole)
    if not wybrane or ekran.komunikat is None:
        return ekran
    komunikat = replace(
        ekran.komunikat, pola=tuple(Brak(etykieta=pole.etykieta, klucz=_klucz(pole)) for pole in wybrane)
    )
    return replace(ekran, komunikat=komunikat, bledy=((_klucz(wybrane[0]), o.komunikat),))


def _pole_adresu(adres: str) -> Pole:
    return Pole(
        "adres",
        "Adres strony na serwerze",
        RodzajPola.TEKST,
        adres,
        placeholder="https://ksiegi.example",
        autouzupelnianie="off",
    )


def _pola_kopii(kopia: KopiaPliku) -> tuple[Pole, ...]:
    return (
        Pole("ssh", "Program ssh", RodzajPola.TEKST, kopia.ssh, autouzupelnianie="off"),
        Pole("host", "Host w ssh", RodzajPola.TEKST, kopia.host, autouzupelnianie="off"),
        Pole("polecenie", "Polecenie na serwerze", RodzajPola.TEKST, kopia.polecenie, autouzupelnianie="off"),
        # Formularz nowej firmy ma pole „katalog” na tej samej stronie, więc kopia ma własną nazwę i kotwicę
        Pole(
            "katalog_kopii",
            "Katalog kopii, ścieżka bezwzględna",
            RodzajPola.TEKST,
            kopia.katalog,
            identyfikator="kopia-katalog",
            autouzupelnianie="off",
        ),
    )


def _ksiegi_do_wyboru(forma: str, opodatkowanie: str) -> tuple[tuple[str, str], ...]:
    """Księgi, które formularz pokazuje dla tej formy i opodatkowania: te, które dopuszcza `DOPUSZCZALNE` silnika.

    Pole pokazuje się tylko przy więcej niż jednej księdze. Przy jednej program ustala księgę sam, więc pusty wynik
    znaczy, że pole Księga się nie pokazuje.
    """
    dozwolone = {
        cechy.ksiega.name
        for cechy in DOPUSZCZALNE
        if cechy.forma.name == forma and cechy.opodatkowanie.name == opodatkowanie
    }
    wybory = tuple(wybor for wybor in _WYBORY_KSIEG if wybor[0] in dozwolone)
    return wybory if len(wybory) > 1 else ()


def _pola_nowej(nowa: NowaFirma) -> tuple[tuple[Pole, ...], tuple[Pole, ...]]:
    """Pola nowej firmy w dwóch częściach. Forma i opodatkowanie odświeżają część po nich, więc pola zależne
    od wyboru pojawiają się i znikają przy zmianie, bez odmowy po wysłaniu formularza."""
    przed = (
        Pole("nip", "NIP firmy", RodzajPola.TEKST, nowa.nip, autouzupelnianie="off", tryb_wpisu="numeric"),
        Pole("nazwa", "Nazwa firmy", RodzajPola.TEKST, nowa.nazwa, autouzupelnianie="off"),
        Pole(
            "forma",
            "Forma",
            RodzajPola.LISTA,
            wybory=nowa.formy,
            wybrane=nowa.forma,
            pusty="Wybierz formę",
            odswieza=True,
        ),
        Pole(
            "opodatkowanie",
            "Opodatkowanie",
            RodzajPola.LISTA,
            wybory=nowa.opodatkowania,
            wybrane=nowa.opodatkowanie,
            pusty="Wybierz opodatkowanie",
            odswieza=True,
        ),
    )
    po: list[Pole] = []
    ksiegi = _ksiegi_do_wyboru(nowa.forma, nowa.opodatkowanie)
    if ksiegi:
        po.append(
            Pole("ksiega", "Księga", RodzajPola.LISTA, wybory=ksiegi, wybrane=nowa.ksiega, pusty="Wybierz księgę")
        )
    if nowa.opodatkowanie == OpodatkowanieNowejFirmy.CIT.name:
        po.append(
            Pole(
                "status_cit",
                "Status CIT",
                RodzajPola.LISTA,
                wybory=nowa.statusy_cit,
                wybrane=nowa.status_cit,
                pusty="Wybierz status podatnika CIT",
            )
        )
        po.append(
            Pole(
                "zaliczki_cit",
                "Zaliczki CIT",
                RodzajPola.LISTA,
                wybory=nowa.zaliczki_wybory_cit,
                wybrane=nowa.zaliczki_cit,
                pusty="Wybierz sposób wpłacania zaliczek",
            )
        )
    po.extend(
        (
            Pole(
                "vat",
                "Status VAT",
                RodzajPola.LISTA,
                wybory=nowa.statusy_vat,
                wybrane=nowa.vat,
                pusty="Wybierz status VAT",
            ),
            Pole("data_rozpoczecia", "Dzień rozpoczęcia", RodzajPola.DATA, nowa.data_rozpoczecia),
            Pole(
                "katalog",
                "Katalog firmy, ścieżka bezwzględna",
                RodzajPola.TEKST,
                nowa.katalog,
                autouzupelnianie="off",
            ),
        )
    )
    return przed, tuple(po)


def plik_okna(ust: UstawieniaStrony) -> Path:
    return ust.rejestr.parent / PLIK_OKNA


def zapisz_dalej(stan: Path, config: Path | None) -> None:
    """Zapisuje, czego chce dotychczasowy program przy kodzie 22: config albo `nowe_ksiegi`, dokładnie jeden klucz.

    Plik leży w katalogu stanu okna, a czyta go ramka po zakończeniu strony.
    """
    dane: dict[str, object] = {"config": str(config)} if config is not None else {"nowe_ksiegi": True}
    stan.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(stan / NAZWA_DALEJ, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as plik:
        json.dump(dane, plik)


def wczytaj_okno(plik: Path) -> OknoPliku:
    """Brak pliku to stan domyślny, nie błąd: instalacja sprzed `okno.toml` działa jak lokalna."""
    if not plik.exists():
        return OknoPliku(tryb="lokalny", widok="okno", adres="", ostatnia="", kopia=None)
    dane = _czytaj_toml(plik)
    if dane is None:
        raise _blad_okna(plik, "nie da się odczytać jako TOML")
    okno = dane.get("okno", {})
    if not isinstance(okno, dict):
        raise _blad_okna(plik, "sekcja [okno] nie jest tabelą")
    tryb = _tekst(okno, "tryb", plik) or "lokalny"
    if tryb not in TRYBY_OKNA:
        raise _blad_okna(plik, f"tryb {tryb} nie istnieje")
    widok = _tekst(okno, "widok", plik) or "okno"
    if widok not in WIDOKI_OKNA:
        raise _blad_okna(plik, f"widok {widok} nie istnieje")
    kopia_surowa = okno.get("kopia")
    kopia: KopiaPliku | None = None
    if kopia_surowa is not None:
        if not isinstance(kopia_surowa, dict):
            raise _blad_okna(plik, "sekcja [okno.kopia] nie jest tabelą")
        kopia = KopiaPliku(
            ssh=_tekst(kopia_surowa, "ssh", plik),
            host=_tekst(kopia_surowa, "host", plik),
            polecenie=_tekst(kopia_surowa, "polecenie", plik),
            katalog=_tekst(kopia_surowa, "katalog", plik),
        )
        if kopia.brakujace():
            raise _blad_okna(plik, "[okno.kopia] ma puste pole")
    return OknoPliku(
        tryb=tryb,
        widok=widok,
        adres=_tekst(okno, "adres", plik),
        ostatnia=_tekst(okno, "ostatnia", plik),
        kopia=kopia,
    )


def zapisz_okno(plik: Path, okno: OknoPliku) -> None:
    """Zapis przez plik tymczasowy i `os.replace`: przerwany zapis nie zostawia pliku ucietego w połowie.

    Formularz ustawień nie zna skrótów ani motywu, więc klucze `skroty` i `motyw` biorą się z pliku i zostają
    po zapisie. Motywu, którego w pliku nie było, nie dopisuje się. Nieczytelny plik albo nieznana wartość to odmowa
    `okno.nieczytelny`, a plik zostaje bez zmian.
    """
    try:
        skroty = wczytaj_skroty(plik)
        motyw = motyw_zapisany(plik)
    except BladOkna as blad:
        raise _blad_okna(plik, str(blad)) from blad
    linie = [
        "# Ustawienia okna tego komputera. Program zapisuje je sam, a config firmy zostaje bez zmian.",
        "[okno]",
        f"tryb = {_tekst_toml(okno.tryb)}",
        f"widok = {_tekst_toml(okno.widok)}",
        f"skroty = {'true' if skroty else 'false'}",
    ]
    if motyw is not None:
        linie.append(f"motyw = {_tekst_toml(motyw)}")
    if okno.adres:
        linie.append(f"adres = {_tekst_toml(okno.adres)}")
    if okno.ostatnia:
        linie.append(f"ostatnia = {_tekst_toml(okno.ostatnia)}")
    if okno.kopia is not None:
        linie += [
            "",
            "[okno.kopia]",
            f"ssh = {_tekst_toml(okno.kopia.ssh)}",
            f"host = {_tekst_toml(okno.kopia.host)}",
            f"polecenie = {_tekst_toml(okno.kopia.polecenie)}",
            f"katalog = {_tekst_toml(okno.kopia.katalog)}",
        ]
    plik.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = plik.with_name(plik.name + ".tmp")
    tymczasowy.write_text("\n".join(linie) + "\n", encoding="utf-8", newline="\n")
    os.replace(tymczasowy, plik)


def kopia_z_configu(config: Path, pole: str = "config") -> KopiaPliku | None:
    """Pola kopii z sekcji `[zdalny]` configu. `katalog_kopii` jest względny wobec katalogu configu, więc staje się ścieżką bezwzględną.

    `pole` to pole formularza, przy którym stoi odmowa, gdy config nie da się odczytać.
    """
    dane = _czytaj_config(config, pole)
    zdalny = dane.get("zdalny")
    if not isinstance(zdalny, dict):
        return None
    katalog = _tekst_bez_bledu(zdalny, "katalog_kopii")
    bezwzgledny = os.path.normpath(config.resolve().parent / katalog) if katalog else ""
    return KopiaPliku(
        ssh=_tekst_bez_bledu(zdalny, "ssh"),
        host=_tekst_bez_bledu(zdalny, "host"),
        polecenie=_tekst_bez_bledu(zdalny, "polecenie"),
        katalog=bezwzgledny,
    )


def podlacz_start(app: FastAPI, ust: UstawieniaStrony, zakoncz: Callable[[int], None]) -> None:
    """Trasy pierwszego uruchomienia i ustawień okna. Działają tylko lokalnie; na serwerze trasy nie istnieją.

    `zakoncz` kończy proces strony kodem wyjścia, po wysłaniu odpowiedzi, żeby ramka mogła wrócić do wyboru programu.
    """
    if ust.tryb is not Tryb.LOKALNY:
        return
    plik = plik_okna(ust)

    @app.get("/pierwsze-uruchomienie")
    def pierwsze_get(request: Request) -> Response:
        return _odpowiedz(request, ust, SZABLON_START, _ekran_startu_get(ust))

    @app.post("/pierwsze-uruchomienie")
    async def pierwsze_post(request: Request) -> Response:
        formularz = await request.form()
        droga = _pole(formularz, "droga")
        try:
            if droga == "istniejacy":
                wpis = wpis_z_configu(Path(_pole(formularz, "config")))
                dopisz_firme(ust.rejestr, wpis)
                return _przekierowanie(request, "/firmy")
            if droga == "serwer":
                teraz = wczytaj_okno(plik)
                okno = OknoPliku(
                    tryb="serwer",
                    widok=teraz.widok,
                    adres=_adres(formularz),
                    ostatnia=teraz.ostatnia,
                    kopia=_kopia_z_formularza(formularz),
                )
                zapisz_okno(plik, okno)
                return _odpowiedz(
                    request,
                    ust,
                    SZABLON_START,
                    _ekran_startu_z_formularza(formularz, ZAPISANO),
                    post=True,
                    po_odpowiedzi=_koniec_po_zapisie(zakoncz),
                )
            if droga == "nowa":
                return _zaloz_nowa(request, ust, formularz)
            if droga == "stara":
                if ust.stan is None:
                    raise ValueError("Strona lokalna nie ma katalogu stanu, więc nie zapisze dalej.json.")
                zapisz_dalej(ust.stan, None)
                return _odpowiedz(
                    request,
                    ust,
                    SZABLON_START,
                    _ekran_startu_z_formularza(formularz, KOMUNIKAT_DOTYCHCZASOWEGO),
                    post=True,
                    po_odpowiedzi=BackgroundTask(zakoncz, KOD_DOTYCHCZASOWEGO),
                )
            raise Odmowa(
                kod="strona.zla_droga",
                komunikat="Nie wiadomo, którą drogę wybrano na pierwszym uruchomieniu.",
                co_dalej="Wybierz istniejący config albo pracę z serwerem.",
                pole="droga",
            )
        except Odmowa as o:
            ekran = _ekran_startu_z_formularza(formularz, komunikat_z_odmowy(o.opis()))
            ekran = _z_odmowy(ekran, ekran.wszystkie_pola(), o)
            return _odpowiedz(request, ust, SZABLON_START, ekran, status=status_formularza((o.opis(),)), post=True)

    @app.post(PRZELICZ_NOWEJ)
    async def pierwsze_nowa_przelicz(request: Request) -> Response:
        # Zmiana formy albo opodatkowania tylko pokazuje pola zależne od wyboru. Nic nie zakłada ani nie sprawdza.
        formularz = await request.form()
        return _odpowiedz(request, ust, SZABLON_START, _ekran_startu_z_formularza(formularz, None), post=True)

    @app.post(PO_KONFIGU_SERWERA)
    async def pierwsze_serwer_z_configu(request: Request) -> Response:
        # Kopia z configu tylko wypełnia pola na ekranie. Zapis czeka na „Zapisz ustawienia”.
        formularz = await request.form()
        try:
            kopia = _kopia_z_configu_formularza(formularz)
        except Odmowa as o:
            ekran = _ekran_startu_z_formularza(formularz, komunikat_z_odmowy(o.opis()))
            ekran = _z_odmowy(ekran, ekran.wszystkie_pola(), o)
            return _odpowiedz(request, ust, SZABLON_START, ekran, status=status_formularza((o.opis(),)), post=True)
        ekran = replace(_ekran_startu_z_formularza(formularz, WYPELNIONO_Z_CONFIGU), kopia=kopia)
        return _odpowiedz(request, ust, SZABLON_START, ekran, post=True)

    @app.get("/ustawienia-okna")
    def ustawienia_get(request: Request) -> Response:
        try:
            okno = wczytaj_okno(plik)
        except Odmowa as o:
            return strona_odmowy(request, o.opis(), 500)
        return _odpowiedz(request, ust, SZABLON_USTAWIEN, _ekran_ustawien(okno, None))

    @app.post("/ustawienia-okna")
    async def ustawienia_post(request: Request) -> Response:
        formularz = await request.form()
        try:
            okno = _okno_z_formularza(formularz, wczytaj_okno(plik))
            zapisz_okno(plik, okno)
        except Odmowa as o:
            ekran = _ekran_ustawien_z_formularza(formularz, komunikat_z_odmowy(o.opis()))
            ekran = _z_odmowy(ekran, ekran.wszystkie_pola(), o)
            return _odpowiedz(request, ust, SZABLON_USTAWIEN, ekran, status=status_formularza((o.opis(),)), post=True)
        return _odpowiedz(
            request,
            ust,
            SZABLON_USTAWIEN,
            _ekran_ustawien(okno, ZAPISANO),
            post=True,
            po_odpowiedzi=_koniec_po_zapisie(zakoncz),
        )


def _koniec_po_zapisie(zakoncz: Callable[[int], None]) -> BackgroundTask:
    return BackgroundTask(zakoncz, KOD_PO_ZAPISIE)


def _odpowiedz(
    request: Request,
    ust: UstawieniaStrony,
    szablon: str,
    e: object,
    status: int = 200,
    *,
    post: bool = False,
    po_odpowiedzi: BackgroundTask | None = None,
) -> Response:
    # Odpowiedź na POST bez przekierowania nie zmienia adresu w przeglądarce, bo adres dotyczy wyniku, nie formularza
    odpowiedz = renderuj(szablon, status, zbuduj_rame(request, ust, None), csrf_tokenu(request), e)
    if post:
        odpowiedz.headers["HX-Push-Url"] = "false"
    odpowiedz.background = po_odpowiedzi
    return odpowiedz


def _ekran_startu_get(ust: UstawieniaStrony) -> EkranStartu:
    # Domyślny katalog nowej firmy to katalog danych programu, obok którego leży podmioty.toml
    nowa = NowaFirma(katalog=str(ust.rejestr.parent))
    return EkranStartu(komunikat=None, droga="", config="", adres="", kopia=PUSTA_KOPIA, nowa=nowa)


def _ekran_startu_z_formularza(
    formularz: FormData, komunikat: Komunikat | None, braki: tuple[str, ...] = ()
) -> EkranStartu:
    return EkranStartu(
        komunikat=komunikat,
        droga=_pole(formularz, "droga"),
        config=_pole(formularz, "config"),
        adres=_pole(formularz, "adres"),
        kopia=_kopia_surowa(formularz),
        config_kopii=_pole(formularz, "config_kopii"),
        nowa=_nowa_z_formularza(formularz, braki),
    )


def _ekran_ustawien(okno: OknoPliku, komunikat: Komunikat | None) -> EkranUstawien:
    return EkranUstawien(
        komunikat=komunikat,
        tryb=okno.tryb,
        widok=okno.widok,
        adres=okno.adres,
        kopia=okno.kopia or PUSTA_KOPIA,
    )


def _ekran_ustawien_z_formularza(formularz: FormData, komunikat: Komunikat | None) -> EkranUstawien:
    return EkranUstawien(
        komunikat=komunikat,
        tryb=_pole(formularz, "tryb"),
        widok=_pole(formularz, "widok"),
        adres=_pole(formularz, "adres"),
        kopia=_kopia_surowa(formularz),
    )


def _okno_z_formularza(formularz: FormData, teraz: OknoPliku) -> OknoPliku:
    tryb = _pole(formularz, "tryb")
    if tryb not in TRYBY_OKNA:
        raise Odmowa(
            kod="okno.zla_wartosc",
            komunikat="Nie wiadomo, czy program ma pracować na tym komputerze, czy z serwerem.",
            co_dalej="Wybierz jedną z dwóch możliwości.",
            pole="tryb",
        )
    widok = _pole(formularz, "widok")
    if widok not in WIDOKI_OKNA:
        raise Odmowa(
            kod="okno.zla_wartosc",
            komunikat="Nie wiadomo, czy okno ma otwierać się w oknie programu, czy w przeglądarce.",
            co_dalej="Wybierz jedną z dwóch możliwości.",
            pole="widok",
        )
    if tryb == "lokalny":
        return OknoPliku(tryb=tryb, widok=widok, adres="", ostatnia=teraz.ostatnia, kopia=None)
    return OknoPliku(
        tryb=tryb,
        widok=widok,
        adres=_adres(formularz),
        ostatnia=teraz.ostatnia,
        kopia=_kopia_z_formularza(formularz),
    )


def wpis_z_configu(config: Path) -> WpisFirmy:
    """NIP i nazwa firmy z `[firma]`. Ścieżka zapisana w rejestrze jest bezwzględna, bo rejestr nie zna katalogu roboczego."""
    dane = _czytaj_config(config)
    firma = dane.get("firma")
    nip = _tekst_bez_bledu(firma, "nip") if isinstance(firma, dict) else ""
    nazwa = _tekst_bez_bledu(firma, "nazwa") if isinstance(firma, dict) else ""
    if len(nip) != 10 or not nip.isdigit() or not nazwa.strip():
        raise Odmowa(
            kod="strona.config_bez_firmy",
            komunikat=f"W pliku {config} brakuje sekcji [firma] z dziesięciocyfrowym NIP-em i nazwą.",
            co_dalej="Wskaż config.toml firmy, w którym [firma] jest uzupełnione.",
            pole="config",
        )
    return WpisFirmy(id=nip, nazwa=nazwa, config=config.resolve())


def _czytaj_config(config: Path, pole: str = "config") -> dict[str, object]:
    if not config.is_absolute() or not config.is_file():
        raise Odmowa(
            kod="strona.config_brak",
            komunikat=f"Nie ma pliku config.toml pod ścieżką {config}.",
            co_dalej="Wpisz pełną ścieżkę do config.toml firmy, która istnieje na tym komputerze.",
            pole=pole,
        )
    dane = _czytaj_toml(config)
    if dane is None:
        raise Odmowa(
            kod="strona.config_nieczytelny",
            komunikat=f"Plik {config} nie jest poprawnym config.toml.",
            co_dalej="Wskaż config.toml firmy, który da się odczytać.",
            pole=pole,
        )
    return dane


def _kopia_surowa(formularz: FormData) -> KopiaPliku:
    return KopiaPliku(
        ssh=_pole(formularz, "ssh"),
        host=_pole(formularz, "host"),
        polecenie=_pole(formularz, "polecenie"),
        katalog=_pole(formularz, "katalog_kopii"),
    )


def _kopia_z_formularza(formularz: FormData) -> KopiaPliku | None:
    """Kopia jest nieobowiązkowa, ale gdy coś wpisano, muszą być wszystkie pola i katalog bezwzględny."""
    kopia = _kopia_surowa(formularz)
    wartosci = (kopia.ssh, kopia.host, kopia.polecenie, kopia.katalog)
    if not any(wartosci):
        return None
    brakujace = kopia.brakujace()
    if brakujace:
        raise Odmowa(
            kod="okno.kopia_niepelna",
            komunikat="Kopia wymaga wszystkich czterech pól: ssh, host, polecenie i katalog.",
            co_dalej="Uzupełnij puste pole albo wyczyść wszystkie cztery.",
            pole="kopia-katalog" if brakujace[0] == "katalog" else brakujace[0],
        )
    if not Path(kopia.katalog).is_absolute():
        raise Odmowa(
            kod="okno.kopia_katalog",
            komunikat="Katalog kopii musi być ścieżką bezwzględną.",
            co_dalej="Wpisz pełną ścieżkę, np. /home/jan/kopie-serwera.",
            pole="kopia-katalog",
        )
    return kopia


def _kopia_z_configu_formularza(formularz: FormData) -> KopiaPliku:
    """Kopia z configu wpisanego w formularzu. Każdy brak to odmowa przy polu, bo pusta kopia nie mówi, czemu jest pusta."""
    config = _pole(formularz, "config_kopii")
    if not config:
        raise Odmowa(
            kod="strona.config_kopii_brak_sciezki",
            komunikat="Nie wpisano ścieżki do configu z sekcją [zdalny].",
            co_dalej="Wpisz pełną ścieżkę do config.toml firmy, np. /home/jan/firma/config.toml.",
            pole="config-kopii",
        )
    kopia = kopia_z_configu(Path(config), "config-kopii")
    if kopia is None:
        raise Odmowa(
            kod="strona.config_bez_kopii",
            komunikat=f"W pliku {config} nie ma sekcji [zdalny], więc pól kopii nie ma skąd wziąć.",
            co_dalej="Wskaż config.toml firmy, który ma sekcję [zdalny], albo wpisz kopię ręcznie.",
            pole="config-kopii",
        )
    brakujace = kopia.brakujace()
    if brakujace:
        nazwy = ", ".join("katalog_kopii" if nazwa == "katalog" else nazwa for nazwa in brakujace)
        raise Odmowa(
            kod="strona.config_kopia_niepelna",
            komunikat=f"Sekcja [zdalny] w pliku {config} nie ma pól: {nazwy}.",
            co_dalej="Uzupełnij sekcję [zdalny] w configu albo wpisz kopię ręcznie.",
            pole="config-kopii",
        )
    return kopia


def _adres(formularz: FormData) -> str:
    adres = _pole(formularz, "adres")
    czesci = urlsplit(adres)
    if czesci.scheme != "https" or not czesci.netloc:
        raise Odmowa(
            kod="okno.zly_adres",
            komunikat="Adres serwera musi zaczynać się od https:// i podawać nazwę hosta.",
            co_dalej="Wpisz adres strony na serwerze, np. https://ksiegi.example.",
            pole="adres",
        )
    # Okno dokleja do adresu własną ścieżkę, więc końcowy ukośnik albo ścieżka z przeglądarki dałyby 404.
    return f"https://{czesci.netloc}"


def _pole(formularz: FormData, klucz: str) -> str:
    wartosc = formularz.get(klucz)
    return wartosc.strip() if isinstance(wartosc, str) else ""


def _czytaj_toml(plik: Path) -> dict[str, object] | None:
    try:
        return tomllib.loads(plik.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None


def _blad_okna(plik: Path, szczegol: str) -> Odmowa:
    return Odmowa(
        kod="okno.nieczytelny",
        komunikat=f"Ustawienia okna w {plik} są nieczytelne: {szczegol}.",
        co_dalej="Popraw plik w edytorze albo usuń go, a program zapyta o ustawienia od nowa.",
    )


def _tekst(sekcja: dict[str, object], klucz: str, plik: Path) -> str:
    wartosc = sekcja.get(klucz, "")
    if not isinstance(wartosc, str):
        raise _blad_okna(plik, f"pole {klucz} nie jest tekstem")
    return wartosc


def _tekst_bez_bledu(sekcja: dict[str, object], klucz: str) -> str:
    wartosc = sekcja.get(klucz, "")
    return wartosc if isinstance(wartosc, str) else ""


def _tekst_toml(wartosc: str) -> str:
    # Ucieczki JSON są też poprawnymi ucieczkami TOML, więc ukośniki wsteczne w ścieżkach Windows zapisują się dosłownie
    return json.dumps(wartosc, ensure_ascii=False)


def _zaloz_nowa(request: Request, ust: UstawieniaStrony, formularz: FormData) -> Response:
    """Zakłada firmę usługą `rdzen.firma_zaloz`. Gdy brakuje modułów, nic nie powstaje, a ekran je wymienia."""
    polecenie = _polecenie_nowej(formularz)
    # Usługa zapisze firmę w nowym katalogu, a rejestr odrzuciłby ten sam NIP dopiero potem, więc sprawdzam go przed zapisem
    if any(wpis.id == polecenie.nip for wpis in firmy(ust)):
        raise Odmowa(
            kod="strona.nip_w_rejestrze",
            komunikat=f"Firma o NIP {polecenie.nip} jest już w rejestrze.",
            co_dalej="Otwórz ją z listy firm albo wpisz NIP firmy, której jeszcze nie ma w programie.",
            pole="nip",
        )
    braki = usluga.moduly_niegotowe(polecenie)
    if braki:
        komunikat = Komunikat(
            ton=Ton.UWAGA,
            co_sie_stalo=usluga.komunikat_niegotowych(braki),
            co_dalej="Firmę załóż w dotychczasowym programie, przyciskiem poniżej.",
        )
        return _odpowiedz(
            request, ust, SZABLON_START, _ekran_startu_z_formularza(formularz, komunikat, braki), post=True
        )
    kontekst = KontekstProgramu(
        katalog_danych=ust.rejestr.parent,
        config=None,
        zegar=ust.zegar,
        przepisy=zbior.wczytaj(),
        wykonawca=Wykonawca(osoba=tozsamosc(request).osoba, wejscie=Wejscie.STRONA),
        id_polecenia=None,
    )
    zalozona = usluga.zaloz_w_rejestrze(kontekst, polecenie)
    # Sesja wiąże się z nową firmą od razu, więc pulpit otwiera się bez ponownego startu
    zmien_firme(request, zalozona.nip)
    return _przekierowanie(request, "/")


def _przekierowanie(request: Request, adres: str) -> Response:
    # htmx zostawia w adresie nagłówek HX-Push-Url z ekranu, więc po zmianie firmy przechodzi na adres pełnym przekierowaniem
    if request.headers.get("HX-Request") == "true":
        odpowiedz = Response(status_code=204)
        odpowiedz.headers["HX-Redirect"] = adres
        return odpowiedz
    return RedirectResponse(adres, status_code=303)


def _polecenie_nowej(formularz: FormData) -> ZalozFirme:
    forma = _wybor(formularz, "forma", _FORMY, "formę firmy")
    opodatkowanie = _wybor(formularz, "opodatkowanie", _OPODATKOWANIA, "opodatkowanie")
    vat = _wybor(formularz, "vat", _STATUSY_VAT, "status VAT")
    katalog = _pole(formularz, "katalog")
    if not katalog:
        raise _pole_wymagane("katalog", "Wpisz katalog firmy.")
    if not Path(katalog).is_absolute():
        # Katalog względny zależałby od miejsca uruchomienia programu, więc wymagam pełnej ścieżki
        raise Odmowa(
            kod="strona.katalog_wzgledny",
            komunikat="Katalog firmy musi być ścieżką bezwzględną.",
            co_dalej="Wpisz pełną ścieżkę katalogu, który jeszcze nie istnieje albo jest pusty.",
            pole="katalog",
        )
    # Gdy firma ma kilka dopuszczalnych ksiąg, program nie wybiera za użytkownika, więc brak wyboru to odmowa przy polu
    # Pola, których formularz nie pokazuje przy tym wyborze, nie trafiają do usługi: zostałyby po zmianie formy
    wybory_ksiag = _ksiegi_do_wyboru(forma.name, opodatkowanie.name)
    ksiega = None
    if wybory_ksiag:
        ksiega = _wybor(formularz, "ksiega", {nazwa: _KSIEGI[nazwa] for nazwa, _ in wybory_ksiag}, "księgę")
    cit = opodatkowanie is OpodatkowanieNowejFirmy.CIT
    status_cit = _STATUSY_CIT.get(_pole(formularz, "status_cit")) if cit else None
    zaliczki_cit = _ZALICZKI_CIT.get(_pole(formularz, "zaliczki_cit")) if cit else None
    return ZalozFirme(
        nip=_pole(formularz, "nip"),
        nazwa=_pole(formularz, "nazwa"),
        forma=forma,
        opodatkowanie=opodatkowanie,
        vat=vat,
        data_rozpoczecia=_data_rozpoczecia(formularz),
        katalog=katalog,
        ksiega=ksiega,
        status_cit=status_cit,
        zaliczki_cit=zaliczki_cit,
    )


def _wybor[E: Enum](formularz: FormData, klucz: str, wybory: Mapping[str, E], opis: str) -> E:
    wartosc = wybory.get(_pole(formularz, klucz))
    if wartosc is None:
        raise _pole_wymagane(klucz, f"Wybierz {opis}.")
    return wartosc


def _data_rozpoczecia(formularz: FormData) -> date:
    tekst = _pole(formularz, "data_rozpoczecia")
    if not tekst:
        raise _pole_wymagane("data_rozpoczecia", "Podaj dzień rozpoczęcia firmy.")
    data = data_z_tekstu(tekst, FormyDaty.KALENDARZ)
    if data is None:
        raise Odmowa(
            kod="strona.zla_data",
            komunikat="Dzień rozpoczęcia nie jest poprawną datą.",
            co_dalej=co_dalej_daty(FormyDaty.KALENDARZ),
            pole="data_rozpoczecia",
        )
    return data


def _pole_wymagane(pole: str, komunikat: str) -> Odmowa:
    return Odmowa(
        kod="strona.pole_wymagane",
        komunikat=komunikat,
        co_dalej="Uzupełnij pole i wyślij formularz ponownie. Nic nie zapisano.",
        pole=pole,
    )


def _nowa_z_formularza(formularz: FormData, braki: tuple[str, ...] = ()) -> NowaFirma:
    return NowaFirma(
        nip=_pole(formularz, "nip"),
        nazwa=_pole(formularz, "nazwa"),
        forma=_pole(formularz, "forma"),
        opodatkowanie=_pole(formularz, "opodatkowanie"),
        vat=_pole(formularz, "vat"),
        data_rozpoczecia=_pole(formularz, "data_rozpoczecia"),
        katalog=_pole(formularz, "katalog"),
        ksiega=_pole(formularz, "ksiega"),
        status_cit=_pole(formularz, "status_cit"),
        zaliczki_cit=_pole(formularz, "zaliczki_cit"),
        braki=braki,
    )
