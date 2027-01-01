"""Dostęp zdalny: jedno żądanie na wejściu procesu, jedna odpowiedź na wyjściu.

Zdalne wykonanie idzie tą samą drogą co CLI: te same teksty pól, ten sam wykonawca
i te same odmowy, tylko z wejściem ZDALNE. Zakres `odczyt` przepuszcza wyłącznie odczyty.
Na wyjściu jest tylko linia JSON i bajty pliku wyniku, więc wiersze logów idą na wyjście błędów.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING, BinaryIO

from eliczydlo.operacje.cli import (
    KOD_ODMOWA,
    KOD_OK,
    KOD_SKLADNIA,
    WZOR_ID,
    _kod,
    _koperta,
    _najgorszy,
    _pliki,
)
from eliczydlo.operacje.deklaracja import (
    KOD_PLIK_ZA_DUZY,
    KOD_ZLE_ROZSZERZENIE,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WynikPlik,
    Zakres,
    sprawdz_plik,
)
from eliczydlo.operacje.srodowisko import KOD_BRAK_CONFIGU, sprawdz_baze_firmy
from eliczydlo.operacje.wejscie_danych import bez_powtorzen, teksty_z_json, z_tekstow
from eliczydlo.operacje.wykonanie import (
    Zlecenie,
    ZlecenieGrupy,
    odczytaj,
    przygotuj,
    przygotuj_wiele,
    wykonaj,
    wykonaj_wiele,
)
from eliczydlo.operacje.zdalny_klient import LIMIT_NAGLOWKA, WERSJA_ZDALNE, OdpowiedzDokumentu, ZadanieZdalne
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.pliki import Plik

if TYPE_CHECKING:
    from pathlib import Path

    from _typeshed import DataclassInstance

    from eliczydlo.operacje.rejestr import OperacjaRejestru
    from eliczydlo.operacje.srodowisko import Srodowisko
    from eliczydlo.operacje.wykonanie import Wykonanie

# Pola żądania. Inny klucz to odmowa, bo program nie zgaduje, dokąd miał trafić.
_POLA_ZADANIA = frozenset({"wersja", "operacja", "id_polecenia", "dane", "potwierdzam", "przepisz", "pliki"})
# Żądanie bez właściciela (pusty `--osoba`): odmowa zanim cokolwiek się wykona.
KOD_BRAK_WLASCICIELA = "zdalne.brak_wlasciciela"


class ZakresZdalny(Enum):
    # ODCZYT przepuszcza tylko odczyty, np. kopię do pobrania
    ODCZYT = auto()
    PELNY = auto()


# Odmowy z `sprawdz_plik`, tej samej reguly co w CLI i na stronie. Tylko one ida kodem odmowy, reszta to skladnia.
_KODY_ODMOWY_PLIKU = frozenset({KOD_PLIK_ZA_DUZY, KOD_ZLE_ROZSZERZENIE})


class _OdmowaPliku(Exception):
    # Plik odrzucony przed czytaniem bajtów. Niesie id polecenia z nagłówka, żeby koperta miała to samo id co przy odmowie programu.
    def __init__(self, odmowa: Odmowa, id_polecenia: str) -> None:
        super().__init__(odmowa.komunikat)
        self.odmowa = odmowa
        self.id_polecenia = id_polecenia


@dataclass(frozen=True, slots=True)
class _Odpowiedz:
    kod: int
    stan: str | None
    id_polecenia: str | None
    wynik: object = None
    odmowy: tuple[OpisOdmowy, ...] = ()
    podglad: object = None
    skrot: str | None = None
    uwagi: tuple[str, ...] = ()
    # Operacje z wieloma dokumentami: wynik każdego dokumentu, w kolejności listy z `dane`
    dokumenty: tuple[OdpowiedzDokumentu, ...] = ()


def obsluz(
    wejscie: BinaryIO,
    wyjscie: BinaryIO,
    *,
    config: Path,
    zakres: ZakresZdalny,
    osoba: str,
    sr: Srodowisko,
) -> int:
    """Czyta jedno żądanie z `wejscie`, wykonuje je i zapisuje jedną odpowiedź na `wyjscie`. Zwraca kod wyjścia."""
    # Bez właściciela nie wiadomo, czyj to zapis, więc odmowa przed czytaniem żądania i przed dotknięciem bazy
    if not osoba.strip():
        odmowa = OpisOdmowy(
            kod=KOD_BRAK_WLASCICIELA,
            komunikat="Żądanie nie podaje właściciela (osoby), więc nie wiadomo, czyje to polecenie.",
            co_dalej="Podaj właściciela w opcji --osoba.",
            pole="osoba",
            przepisy=(),
        )
        return _wyslij(wyjscie, _Odpowiedz(KOD_SKLADNIA, "odmowa", None, odmowy=(odmowa,)))
    try:
        zadanie = _czytaj_zadanie(wejscie, sr)
    except _OdmowaPliku as blad:
        # Odmowa pliku to odmowa programu, więc kod jak w CLI, a id polecenia już znany z nagłówka
        return _wyslij(wyjscie, _Odpowiedz(KOD_ODMOWA, "odmowa", blad.id_polecenia, odmowy=(blad.odmowa.opis(),)))
    except Odmowa as blad:
        return _wyslij(wyjscie, _Odpowiedz(KOD_SKLADNIA, "odmowa", None, odmowy=(blad.opis(),)))
    # Brak pliku configu to odmowa w tej samej kopercie co inne odmowy, a nie wyjątek z odczytu firmy.
    if not config.is_file():
        odmowa = OpisOdmowy(
            kod=KOD_BRAK_CONFIGU,
            komunikat="Nie ma pliku configu wskazanej firmy.",
            co_dalej="Wskaż istniejący config.toml firmy albo załóż firmę ponownie.",
            pole=None,
            przepisy=(),
        )
        return _wyslij(wyjscie, _Odpowiedz(KOD_ODMOWA, "odmowa", zadanie.id_polecenia, odmowy=(odmowa,)))
    try:
        odpowiedz = _wykonaj(sr, config, Wykonawca(osoba=osoba, wejscie=Wejscie.ZDALNE), zakres, zadanie)
    except Odmowa as blad:
        odpowiedz = _Odpowiedz(KOD_ODMOWA, "odmowa", zadanie.id_polecenia, odmowy=(blad.opis(),))
    return _wyslij(wyjscie, odpowiedz)


def _wykonaj(
    sr: Srodowisko, config: Path, wykonawca: Wykonawca, zakres: ZakresZdalny, zadanie: ZadanieZdalne
) -> _Odpowiedz:
    op = _operacja(sr, zadanie.operacja)
    _sprawdz_zakres(op, zakres)
    _sprawdz_potwierdzenie(op, zadanie)
    # Config bez pliku bazy to firma niezałożona albo z przeniesioną bazą. Nieznana operacja i zły zakres mają
    # pierwszeństwo, bo ich przywrócenie bazy nie naprawi.
    sprawdz_baze_firmy(sr, config)
    if _wiele(op):
        return _wykonaj_wiele(sr, config, wykonawca, op, zadanie)
    teksty = teksty_z_json(op, zadanie.dane)
    dane = z_tekstow(op, teksty, dict(zadanie.pliki))
    if isinstance(dane, tuple):
        return _Odpowiedz(KOD_ODMOWA, "odmowa", zadanie.id_polecenia, odmowy=dane)
    if op.skutek is Skutek.ODCZYT:
        return _odczyt(sr, config, wykonawca, op, dane)
    if op.potwierdzenie is not None and zadanie.potwierdzam is None:
        przyg = przygotuj(sr, config, wykonawca, op, dane)
        return _Odpowiedz(KOD_OK, None, zadanie.id_polecenia, podglad=przyg.podglad, skrot=przyg.skrot)
    wynik = wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=wykonawca,
            op=op,
            dane=dane,
            id_polecenia=zadanie.id_polecenia,
            skrot=zadanie.potwierdzam,
            przepisane=zadanie.przepisz,
        ),
    )
    return _z_wykonania(wynik)


def _odczyt(
    sr: Srodowisko, config: Path, wykonawca: Wykonawca, op: OperacjaRejestru, dane: DataclassInstance
) -> _Odpowiedz:
    wynik = odczytaj(sr, config, wykonawca, op, dane)
    if isinstance(op.wynik, WynikPlik) and isinstance(wynik, Plik) and len(wynik.tresc) > op.wynik.limit_bajtow:
        raise Odmowa(
            kod="operacje.plik_za_duzy",
            komunikat=f"Plik ma {len(wynik.tresc)} bajtów, a limit to {op.wynik.limit_bajtow}.",
            co_dalej="Zawęź zakres albo pobierz plik z programu na tym komputerze.",
        )
    return _Odpowiedz(KOD_OK, StanWykonania.WYKONANE.name.lower(), None, wynik=wynik)


def _z_wykonania(wynik: Wykonanie[object]) -> _Odpowiedz:
    return _Odpowiedz(
        kod=_kod(wynik.stan),
        stan=wynik.stan.name.lower(),
        id_polecenia=wynik.id_polecenia,
        wynik=wynik.wynik,
        odmowy=() if wynik.odmowa is None else (wynik.odmowa,),
        uwagi=wynik.uwagi,
    )


def _wiele(op: OperacjaRejestru) -> bool:
    return op.potwierdzenie is not None and op.potwierdzenie.wiele is not None


def _wykonaj_wiele(
    sr: Srodowisko, config: Path, wykonawca: Wykonawca, op: OperacjaRejestru, zadanie: ZadanieZdalne
) -> _Odpowiedz:
    # Dokumenty idą listą obiektów w `dane`, a każdy obiekt to jeden dokument, jak powtórzona opcja w CLI
    pliki = dict(zadanie.pliki)
    dokumenty: list[DataclassInstance] = []
    odmowy: list[OpisOdmowy] = []
    for teksty_dokumentu in _lista_dokumentow(zadanie.dane):
        teksty = teksty_z_json(op, json.dumps(teksty_dokumentu, ensure_ascii=False))
        wynik = z_tekstow(op, teksty, pliki)
        if isinstance(wynik, tuple):
            odmowy.extend(wynik)
        else:
            dokumenty.append(wynik)
    if odmowy:
        # Odmowa jednego dokumentu zatrzymuje całość, więc nic nie zostaje zlecone
        return _Odpowiedz(KOD_ODMOWA, "odmowa", zadanie.id_polecenia, odmowy=tuple(odmowy))
    if zadanie.potwierdzam is None:
        try:
            grupa = przygotuj_wiele(sr, config, wykonawca, op, tuple(dokumenty))
        except Odmowa as blad:
            return _Odpowiedz(KOD_ODMOWA, "odmowa", zadanie.id_polecenia, odmowy=(blad.opis(),))
        return _Odpowiedz(KOD_OK, None, zadanie.id_polecenia, podglad=grupa, skrot=grupa.skrot)
    wyniki = wykonaj_wiele(
        sr,
        ZlecenieGrupy(
            config=config,
            wykonawca=wykonawca,
            op=op,
            dane=tuple(dokumenty),
            id_polecenia=zadanie.id_polecenia,
            # Wspólne id grupy jest też id polecenia, tak jak w CLI
            id_grupy=zadanie.id_polecenia,
            skrot=zadanie.potwierdzam,
            przepisane=zadanie.przepisz,
        ),
    )
    return _z_wynikow_grupy(zadanie.id_polecenia, wyniki)


def _lista_dokumentow(dane: str) -> list[object]:
    # Ta sama kontrola powtórzonych kluczy co przy jednym dokumencie. Bez niej `json.loads` po cichu wybiera ostatni zapis.
    try:
        wartosc: object = json.loads(dane, object_pairs_hook=bez_powtorzen)
    except json.JSONDecodeError:
        wartosc = None
    if not isinstance(wartosc, list) or not wartosc:
        raise Odmowa(
            kod="zdalne.zla_skladnia",
            komunikat="Wiele dokumentów podaje się jako niepustą listę obiektów w polu dane.",
            co_dalej="Wyślij jeden obiekt z polami na każdy dokument.",
            pole="dane",
        )
    return wartosc


def _z_wynikow_grupy(id_grupy: str, wyniki: tuple[Wykonanie[object], ...]) -> _Odpowiedz:
    # Kod grupy to kod najgorszego dokumentu, tak jak w CLI; stan grupy to stan tego dokumentu
    kod = _najgorszy([_kod(wynik.stan) for wynik in wyniki])
    najgorszy = next(wynik for wynik in wyniki if _kod(wynik.stan) == kod)
    return _Odpowiedz(
        kod=kod,
        stan=najgorszy.stan.name.lower(),
        id_polecenia=id_grupy,
        dokumenty=tuple(_dokument(wynik) for wynik in wyniki),
    )


def _dokument(wynik: Wykonanie[object]) -> OdpowiedzDokumentu:
    return OdpowiedzDokumentu(
        id_polecenia=wynik.id_polecenia,
        stan=wynik.stan.name.lower(),
        wynik=wynik.wynik,
        odmowa=() if wynik.odmowa is None else (wynik.odmowa,),
        uwagi=wynik.uwagi,
    )


def _operacja(sr: Srodowisko, klucz: str) -> OperacjaRejestru:
    try:
        return sr.rejestr.operacja(klucz)
    except KeyError:
        raise Odmowa(
            kod="operacje.nieznana_operacja",
            komunikat=f"Nie ma operacji „{klucz}”.",
            co_dalej="Wpisz klucz operacji z listy poleceń programu.",
        ) from None


def _sprawdz_zakres(op: OperacjaRejestru, zakres: ZakresZdalny) -> None:
    if op.zakres is Zakres.PROGRAM:
        raise Odmowa(
            kod="zdalne.zakres_programu",
            komunikat=f"Operacja „{op.nazwa}” działa bez firmy, więc nie idzie zdalnie.",
            co_dalej="Uruchom ją lokalnie, w programie na tym komputerze.",
        )
    if zakres is ZakresZdalny.ODCZYT and op.skutek is not Skutek.ODCZYT:
        raise Odmowa(
            kod="zdalne.zakres_odczytu",
            komunikat=f"Ten dostęp pozwala tylko na odczyt, a „{op.nazwa}” zmienia dane.",
            co_dalej="Wykonaj tę operację lokalnie.",
        )


def _sprawdz_potwierdzenie(op: OperacjaRejestru, zadanie: ZadanieZdalne) -> None:
    if op.potwierdzenie is None:
        for pole, wartosc in (("potwierdzam", zadanie.potwierdzam), ("przepisz", zadanie.przepisz)):
            if wartosc is not None:
                raise Odmowa(
                    kod="operacje.nieznane_pole",
                    komunikat=f"Operacja „{op.nazwa}” nie ma potwierdzenia, więc nie przyjmuje pola {pole}.",
                    co_dalej=f"Usuń pole {pole} z żądania.",
                    pole=pole,
                )


def _czytaj_zadanie(wejscie: BinaryIO, sr: Srodowisko) -> ZadanieZdalne:
    linia = wejscie.readline(LIMIT_NAGLOWKA + 1)
    if not linia.endswith(b"\n"):
        raise Odmowa(
            kod="zdalne.zla_skladnia",
            komunikat="Żądanie nie jest jedną linią JSON albo jest za długie.",
            co_dalej="Wyślij jedno żądanie zakończone znakiem nowej linii.",
        )
    try:
        naglowek: object = json.loads(linia)
    except json.JSONDecodeError as blad:
        raise Odmowa(
            kod="zdalne.zla_skladnia",
            komunikat=f"Żądanie nie jest poprawnym JSON-em: {blad.msg}.",
            co_dalej="Wyślij żądanie w formacie protokołu.",
        ) from None
    if not isinstance(naglowek, dict):
        raise Odmowa(
            kod="zdalne.zla_skladnia",
            komunikat="Żądanie musi być obiektem JSON.",
            co_dalej="Wyślij żądanie w formacie protokołu.",
        )
    if naglowek.get("wersja") != WERSJA_ZDALNE:
        raise Odmowa(
            kod="zdalne.zla_wersja",
            komunikat=f"Żądanie ma inną wersję protokołu niż {WERSJA_ZDALNE}.",
            co_dalej="Zaktualizuj klienta albo serwer, żeby mieli tę samą wersję.",
        )
    for klucz in sorted(str(k) for k in naglowek):
        if klucz not in _POLA_ZADANIA:
            raise Odmowa(
                kod="operacje.nieznane_pole",
                komunikat=f"Nie ma pola „{klucz}”.",
                co_dalej="Usuń to pole albo wpisz nazwę pola z protokołu.",
                pole=klucz,
            )
    id_polecenia = _wymagany_napis(naglowek, "id_polecenia")
    if WZOR_ID.fullmatch(id_polecenia) is None:
        raise Odmowa(
            kod="zdalne.zly_id",
            komunikat="Identyfikator polecenia to 32 znaki szesnastkowe.",
            co_dalej="Podaj identyfikator w formacie protokołu.",
            pole="id_polecenia",
        )
    dane = _napis_lub_brak(naglowek, "dane")
    operacja = _wymagany_napis(naglowek, "operacja")
    try:
        pliki = _czytaj_pliki(wejscie, naglowek.get("pliki"), sr, operacja)
    except Odmowa as blad:
        # Tylko odmowa pliku dostaje kod odmowy i id. Pozostałe błędy protokołu zostają składnią.
        if blad.kod not in _KODY_ODMOWY_PLIKU:
            raise
        raise _OdmowaPliku(blad, id_polecenia) from None
    return ZadanieZdalne(
        operacja=operacja,
        id_polecenia=id_polecenia,
        dane="{}" if dane is None else dane,
        potwierdzam=_napis_lub_brak(naglowek, "potwierdzam"),
        przepisz=_napis_lub_brak(naglowek, "przepisz"),
        pliki=pliki,
    )


def _czytaj_pliki(
    wejscie: BinaryIO, opisy: object, sr: Srodowisko, operacja: str
) -> tuple[tuple[str, Plik], ...]:
    if opisy is None:
        return ()
    if not isinstance(opisy, list):
        raise Odmowa(
            kod="zdalne.zla_skladnia",
            komunikat="Pole pliki musi być listą.",
            co_dalej="Wyślij listę opisów plików.",
            pole="pliki",
        )
    wynik: list[tuple[str, Plik]] = []
    for opis in opisy:
        if not isinstance(opis, dict):
            raise Odmowa(
                kod="zdalne.zla_skladnia",
                komunikat="Opis pliku musi być obiektem JSON.",
                co_dalej="Wyślij opis pliku w formacie protokołu.",
                pole="pliki",
            )
        pole = _wymagany_napis(opis, "pole")
        nazwa = _wymagany_napis(opis, "nazwa")
        bajty = opis.get("bajty")
        if not isinstance(bajty, int) or isinstance(bajty, bool) or bajty < 0:
            raise Odmowa(
                kod="zdalne.zla_skladnia",
                komunikat=f"Plik „{nazwa}” nie ma poprawnej liczby bajtów.",
                co_dalej="Podaj liczbę bajtów pliku.",
                pole=pole,
            )
        # Ta sama reguła co w CLI i na stronie, ale sprawdzona przed czytaniem: `bajty` poda klient
        try:
            sprawdz_plik(_deklaracja_pola(_operacja(sr, operacja).pola, pole), nazwa, bajty)
        except Odmowa as blad:
            raise blad.z_polem(pole) from None
        tresc = wejscie.read(bajty)
        if len(tresc) != bajty:
            raise Odmowa(
                kod="zdalne.przerwane",
                komunikat=f"Żądanie skończyło się w połowie pliku „{nazwa}”.",
                co_dalej="Wyślij plik ponownie.",
                pole=pole,
            )
        if hashlib.sha256(tresc).hexdigest() != _wymagany_napis(opis, "sha256"):
            raise Odmowa(
                kod="zdalne.plik_sha256",
                komunikat=f"Plik „{nazwa}” ma inny skrót sha256 niż podano.",
                co_dalej="Wyślij plik ponownie.",
                pole=pole,
            )
        wynik.append((pole, Plik(nazwa=nazwa, typ_mime=_wymagany_napis(opis, "typ_mime"), tresc=tresc)))
    return tuple(wynik)


def _deklaracja_pola(pola: tuple[PoleWejscia, ...], sciezka: str) -> PoleWejscia:
    # Pole w pozycji ma w nazwie indeks, np. `pozycje.0.plik`. Indeks nie jest częścią deklaracji.
    czesci = [czesc for czesc in sciezka.split(".") if not czesc.isdigit()]
    znalezione: PoleWejscia | None = None
    aktualne = pola
    for czesc in czesci:
        znalezione = next((pole for pole in aktualne if pole.nazwa == czesc), None)
        if znalezione is None:
            break
        aktualne = znalezione.pozycje
    if znalezione is None:
        raise Odmowa(
            kod="operacje.nieznane_pole",
            komunikat=f"Nie ma pola pliku „{sciezka}”.",
            co_dalej="Usuń ten plik z żądania albo wpisz nazwę pola z deklaracji operacji.",
            pole=sciezka,
        )
    return znalezione


def _wymagany_napis(naglowek: dict[str, object], klucz: str) -> str:
    wartosc = naglowek.get(klucz)
    if not isinstance(wartosc, str):
        raise Odmowa(
            kod="zdalne.zla_skladnia",
            komunikat=f"Żądanie nie ma napisu w polu „{klucz}”.",
            co_dalej="Uzupełnij pole zgodnie z protokołem.",
            pole=klucz,
        )
    return wartosc


def _napis_lub_brak(naglowek: dict[str, object], klucz: str) -> str | None:
    if naglowek.get(klucz) is None:
        return None
    return _wymagany_napis(naglowek, klucz)


def _wyslij(wyjscie: BinaryIO, odpowiedz: _Odpowiedz) -> int:
    linia = _koperta(
        stan=odpowiedz.stan,
        id_polecenia=odpowiedz.id_polecenia,
        wynik=odpowiedz.wynik,
        odmowa=odpowiedz.odmowy,
        podglad=odpowiedz.podglad,
        skrot=odpowiedz.skrot,
        uwagi=odpowiedz.uwagi,
        pliki=_pliki(odpowiedz.wynik),
        dokumenty=odpowiedz.dokumenty or None,
    )
    wyjscie.write(linia.encode("utf-8") + b"\n")
    if isinstance(odpowiedz.wynik, Plik):
        wyjscie.write(odpowiedz.wynik.tresc)
    wyjscie.flush()
    return odpowiedz.kod
