"""Przeniesienie kursów walut, profili, ustawień, kartotek firmy i wpłat do urzędów z modułu rdzen.

Kartoteki to podmiot, forma prawna, osoby, umowy, wspólnicy, okresy zawieszenia, kontrahenci i zmiany ustawień.

Los kluczy `config.toml` jest w `los_konfiguracji.tsv`. Wpis bez daty obowiązywania nie trafia do bazy,
dopóki użytkownik nie poda dnia, bo stary program nie zapisał okna, w którym obowiązywał.
"""

from __future__ import annotations

import calendar
import json
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TypeVar

from eliczydlo.moduly.rdzen.dane_firma import AdresFirmy, PkdFirmy, adres_do_json, pkd_do_json
from eliczydlo.moduly.rdzen.dane_zapisy import RODZAJE_WPLAT
from eliczydlo.moduly.rdzen.numery import dane_z_pesel
from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.budowa import CO_DALEJ_OBCY_PODMIOT
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, id_sprawy
from eliczydlo.przeniesienie.chwila import na_utc
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.moduly import rdzen_dokumenty, rdzen_dziennik
from eliczydlo.przeniesienie.wartosci import wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.firma import DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA, Cechy, Forma, Ksiega, Opodatkowanie

LOS_KONFIGURACJI = Path(__file__).resolve().parents[1] / "los_konfiguracji.tsv"

# Wartości kolumny `cel` tabeli kurs_waluty, zgodne z los_tabel.tsv dla każdej starej tabeli kursów.
CEL_EBC = "sme_waluta"
CEL_EURO_SME = "sme_euro"
CEL_MALY_PODATNIK = "maly_podatnik"
CEL_OSS = "oss"

# Obie wartości trafiają do jednego wiersza, więc pętla po configu ich nie bierze osobno.
_NIP_PRACODAWCOW = "podatki.nip_pracodawcow"
_BRAK_PRACODAWCOW = "podatki.brak_pracodawcow"
_OSOBNO = frozenset((_NIP_PRACODAWCOW, _BRAK_PRACODAWCOW))
# Nazwa firmy: stara tabela `podmiot` jej nie ma, więc żyje w `ustawienie` i dzień bierze z początku działalności.
_KLUCZ_NAZWY_FIRMY = "firma.nazwa"
# Klucze o firmie zapisuje `_podmiot` i `_forma_prawna`, bo ich tabele nie są ustawieniami.
_TABELE_PODMIOTU = frozenset(("podmiot", "forma_prawna"))
# Wzorzec NIP i identyfikatora kontrahenta z kodem PL. Inne identyfikatory zostają bez NIP.
_NIP = re.compile(r"[0-9]{10}")
_PL_NIP = re.compile(r"PL[0-9]{10}")
# Czas zapisu w nowej bazie: UTC z milisekundami i końcówką `Z`. Stare tabele z DEFAULT strftime mają ten sam kształt.
_CZAS_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")
_T = TypeVar("_T")
# Migracja 0044 zapisuje `umowa.utworzono` przez datetime('now'), czyli bez strefy. Zamiana na UTC wymaga tej migracji.
_MIGRACJA_UTWORZONO_UMOWY = "0044"
_KLUCZ_STATUS_VAT = "dzialalnosc.status_vat"
# Adres i PKD usługa firmy czyta jako JSON, więc z configu nie przenoszą się jako goły tekst.
_KLUCZE_JSON_FIRMY = ("firma.adres", "firma.pkd")
# Usługa firmy czyta jedno pole `firma.email`, a stary config ma e-mail osobno dla każdej formy.
_KLUCZE_EMAILU = ("podatnik.email", "spolka.email")
_SIEDZIBA_WYMAGANE = ("wojewodztwo", "powiat", "gmina", "miejscowosc", "kod_pocztowy", "nr_domu")
_SIEDZIBA_OPCJONALNE = ("ulica", "nr_lokalu")
# Config nie ma kraju siedziby, bo KodKraju schemat ustala jako PL. Przyjęta nazwa to ta sama, co w przykładach adresu firmy w testach.
_KRAJ_SIEDZIBY = "Polska"
# Pola osoby, które w starej i nowej tabeli nazywają się tak samo.
_OSOBA_TAKIE_SAME = (
    "imie",
    "nazwisko",
    "pesel",
    "rola",
    "adres_wojewodztwo",
    "adres_powiat",
    "adres_gmina",
    "adres_miejscowosc",
    "adres_ulica",
    "adres_nr_domu",
    "adres_nr_lokalu",
    "adres_kod_pocztowy",
    "kod_urzedu_skarbowego",
    "nazwisko_rodowe",
    "obywatelstwo",
    "kod_zawodu",
    "zameldowanie_kod",
    "zameldowanie_miejscowosc",
    "zameldowanie_gmina",
    "zameldowanie_ulica",
    "zameldowanie_dom",
    "zameldowanie_lokal",
    "zameldowanie_telefon",
    "zamieszkanie_kod",
    "zamieszkanie_miejscowosc",
    "zamieszkanie_gmina",
    "zamieszkanie_ulica",
    "zamieszkanie_dom",
    "zamieszkanie_lokal",
    "zamieszkanie_telefon",
    "korespondencja_kod",
    "korespondencja_miejscowosc",
    "korespondencja_ulica",
    "korespondencja_dom",
    "korespondencja_lokal",
    "korespondencja_telefon",
    "kod_oddzialu_nfz",
)

# Odpowiedniki starych wartości profilu w 0001_rdzen.sql. Wartość spoza słownika to odmowa, nie domysł.
_FORMY_PIT: dict[str, str] = {"liniowy": "LINIOWY", "skala": "SKALA", "ryczalt": "RYCZALT"}
_STATUSY_VAT: frozenset[str] = frozenset(("czynny", "zwolniony", "niezarejestrowany"))
_CZESTOTLIWOSCI_JPK: frozenset[str] = frozenset(("miesieczna", "kwartalna"))
_SPOSOBY_ZALICZEK: frozenset[str] = frozenset(("miesieczne", "kwartalne", "uproszczone"))
_FORMA_KARTA = "karta"
_FORMA_KONFIGU = "podatki.forma_opodatkowania"
# Domyślny sposób wpłat ryczałtu z art. 21 ust. 1. Kwartalny sposób zapisuje się w zaliczkach profilu PIT, bo tam ryczałt ma swój sposób.
_WPLATY_RYCZALTU_DOMYSLNE = "miesieczna"
_WPLATY_RYCZALTU_KWARTALNE = "kwartalna"
_ZALICZKI_KWARTALNE = "kwartalne"
_FORMA_RYCZALT = "ryczalt"
_MODUL_RYCZALTU = "ryczalt"
_MODUL_VAT = "vat"
# Odpowiedzi bez miejsca w rdzeniu. Pusta wartość przechodzi, a każda inna daje odmowę z nazwą modułu, który je obsłuży.
_ODPOWIEDZI_MODULU: tuple[tuple[str, str], ...] = (
    ("wylaczenia_art113", _MODUL_VAT),
    ("posrednik_art2pkt25b", _MODUL_VAT),
)
_Wiersz = Mapping[str, int | float | str | bytes | None]


@dataclass(frozen=True, slots=True)
class _Kurs:
    z: Pochodzenie
    cel: str
    waluta: str
    w_walucie: str
    na: str
    data_kursu: str
    kurs: str
    tabela: str | None
    data_publikacji: str | None
    zrodlo: str | None
    # Czas zapisu wpisu; stara baza trzyma go tylko przy małym podatniku, a jego kolumna jest w `kurs_waluty.utworzono`.
    wpisano_ts: str | None = None


@dataclass(frozen=True, slots=True)
class _Los:
    los: str
    tabela: str
    kolumna: str


@dataclass(frozen=True, slots=True)
class _ZmianaStatusu:
    z: Pochodzenie
    dzien: date
    status: str


@dataclass(frozen=True, slots=True)
class _OknoVat:
    od: date
    do: date | None
    status: str
    zrodla: tuple[Pochodzenie, ...]


def kartoteki(z: Zrodlo, c: Cel) -> None:
    _kursy(z, c)
    _ustawienia(z, c)
    _forma_w_configu(z, c)
    wpis = _wpis_przeksztalcenia(z, c)
    _profile(z, c, wpis)
    _status_vat_z_configu(z, c, wpis)
    _podmiot(z, c)
    _forma_prawna(z, c, wpis)
    _osoby(z, c)
    _umowy(z, c)
    _wspolnicy(z, c)
    _okresy_zawieszenia(z, c)
    _kontrahenci(z, c)
    _zmiany_ustawien(z, c)


def zapisy(z: Zrodlo, c: Cel) -> None:
    _wplaty(z, c)


LADOWANIE: tuple[Ladowanie, ...] = (
    Ladowanie(faza=Faza.KARTOTEKI, funkcja=kartoteki),
    Ladowanie(faza=Faza.ZAPISY, funkcja=zapisy),
    *rdzen_dokumenty.LADOWANIE,
    *rdzen_dziennik.LADOWANIE,
)


def _kursy(z: Zrodlo, c: Cel) -> None:
    grupy: dict[tuple[str, str, str, str], list[_Kurs]] = {}
    for kurs in _kursy_ze_starych_tabel(z, c):
        with wiersz_starej(c, kurs.z.stara_tabela, kurs.z.stare_id):
            odczyt.kurs("kurs", kurs.kurs)
            grupy.setdefault((kurs.cel, kurs.waluta, kurs.w_walucie, kurs.na), []).append(kurs)
    for (_, waluta, w_walucie, na), wiersze in grupy.items():
        zrodla = tuple(w.z for w in wiersze)
        wybrany = _wybrany_kurs(c, zrodla, waluta, w_walucie, na, wiersze)
        if wybrany is None:
            continue
        wiersz: dict[str, SqlWartosc] = {
            "cel": wybrany.cel,
            "waluta": waluta,
            "w_walucie": w_walucie,
            "na": na,
            "data_kursu": wybrany.data_kursu,
            "kurs": wybrany.kurs,
            "tabela": wybrany.tabela,
            "data_publikacji": wybrany.data_publikacji,
            "zrodlo": wybrany.zrodlo,
        }
        if wybrany.wpisano_ts is not None:
            utworzono = _czas_zapisu(c, (wybrany.z,), wybrany.wpisano_ts)
            if utworzono is not None:
                wiersz["utworzono"] = utworzono
        c.wstaw("kurs_waluty", wiersz, zrodla=zrodla)
        # Odrzucony wiersz różni się od wybranego w polach, które dowód porównuje. Przyjmuje się je tylko z wyboru użytkownika.
        sprawa = id_sprawy("rdzen.kurs_roznica", zrodla)
        for w in wiersze:
            for kolumna in _kolumny_roznic(w, wybrany):
                c.przyjmij_roznice(w.z, kolumna, sprawa)


def _kolumny_roznic(w: _Kurs, wybrany: _Kurs) -> tuple[str, ...]:
    """Kolumny, w których odtworzenie zwróci wartość wybranego wiersza, a stary wiersz ma inną.

    Dzień kursu EBC, euro i OSS jest w kluczu starej tabeli, więc jego różnica nie wchodzi w dowód i tu jej nie ma.
    Mały podatnik ma klucz `id`, a dzień, tabelę i datę publikacji ma w wierszu.
    """
    roznice: list[str] = []
    kolumna_kursu = "kurs_pln" if w.z.stara_tabela == "oss_kurs_ebc" else "kurs"
    if Decimal(w.kurs) != Decimal(wybrany.kurs):
        roznice.append(kolumna_kursu)
    if w.z.stara_tabela == "maly_podatnik_kurs":
        if w.data_kursu != wybrany.data_kursu:
            roznice.append("dzien_kursu")
        if w.tabela != wybrany.tabela:
            roznice.append("tabela")
        if w.data_publikacji != wybrany.data_publikacji:
            roznice.append("data_publikacji")
        if w.wpisano_ts != wybrany.wpisano_ts:
            roznice.append("wpisano_ts")
    elif (w.zrodlo or None) != (wybrany.zrodlo or None):
        roznice.append("zrodlo")
    return tuple(roznice)


def _wybrany_kurs(
    c: Cel,
    zrodla: tuple[Pochodzenie, ...],
    waluta: str,
    w_walucie: str,
    na: str,
    wiersze: list[_Kurs],
) -> _Kurs | None:
    """Wiersz, z którego bierze się dzień, kurs i opis nowego wiersza, albo `None`, gdy użytkownik jeszcze nie wybrał.

    Ta gałąź jest obroną przed danymi spoza schematu: przy danych zgodnych ze starym schematem grupa ma jeden wiersz,
    bo klucze są po roku (EBC, euro SME, mały podatnik) albo po dniu, a `_na_oss` przypisuje jeden dzień do końca kwartału.
    """
    wybrane: dict[tuple[str, Decimal, tuple[tuple[str, str], ...]], _Kurs] = {}
    for w in wiersze:
        # Liczby porównuje się jako Decimal, więc 4.25 i 4.2500 w tym samym dniu i z tym samym opisem to jedna pozycja.
        wybrane.setdefault((w.data_kursu, Decimal(w.kurs), _opis(w)), w)
    if len(wybrane) == 1:
        return next(iter(wybrane.values()))
    opcje = {_etykieta(w): w for w in sorted(wybrane.values(), key=lambda w: (w.data_kursu, Decimal(w.kurs)))}
    # Inny dzień, kurs albo opis w tej samej grupie to pytanie do użytkownika, bo żaden z nich nie jest błędem programu.
    wybor = c.sprawa(
        "rdzen.kurs_roznica",
        zrodla,
        f"Kursy {waluta} do {w_walucie} za {na} różnią się: {', '.join(opcje)}. Wybierz dzień i kurs.",
        tuple(opcje),
    )
    return None if wybor is None else opcje[wybor]


def _opis(w: _Kurs) -> tuple[tuple[str, str], ...]:
    # Niepuste pola opisowe wiersza: zródło, tabela i data publikacji. Puste nie odróżniają wierszy.
    pola = {"zrodlo": w.zrodlo, "tabela": w.tabela, "data_publikacji": w.data_publikacji}
    return tuple(sorted((k, v) for k, v in pola.items() if v))


def _etykieta(w: _Kurs) -> str:
    opis = ", ".join(f"{k} {v}" for k, v in _opis(w))
    return " ".join(czesc for czesc in (w.data_kursu, w.kurs, f"({opis})" if opis else "") if czesc)


def _kursy_ze_starych_tabel(z: Zrodlo, c: Cel) -> Iterator[_Kurs]:
    for w in z.wiersze("kurs_ebc_waluty"):
        rok, dzien = _napis(w["rok"]), _napis(w["dzien_kursu"])
        waluta_stara = _napis(w["waluta"])
        # Stara tabela trzyma walutę obcą i kurs za 1 euro. Nowy wiersz to 1 EUR = kurs w tej walucie.
        yield _Kurs(
            z=Pochodzenie("kurs_ebc_waluty", json.dumps([rok, waluta_stara, dzien], ensure_ascii=False)),
            cel=CEL_EBC,
            waluta="EUR",
            w_walucie=waluta_stara,
            na=rok,
            data_kursu=dzien,
            kurs=_napis(w["kurs"]),
            tabela=None,
            data_publikacji=None,
            zrodlo=odczyt.tekst(w["zrodlo"]),
        )
    for w in z.wiersze("kurs_euro_sme"):
        rok, dzien = _napis(w["rok"]), _napis(w["dzien_kursu"])
        yield _Kurs(
            z=Pochodzenie("kurs_euro_sme", json.dumps([rok, dzien], ensure_ascii=False)),
            cel=CEL_EURO_SME,
            waluta="EUR",
            w_walucie="PLN",
            na=rok,
            data_kursu=dzien,
            kurs=_napis(w["kurs"]),
            tabela=None,
            data_publikacji=None,
            zrodlo=odczyt.tekst(w["zrodlo"]),
        )
    for w in z.wiersze("maly_podatnik_kurs"):
        dzien_kursu: date | None = None
        with wiersz_starej(c, "maly_podatnik_kurs", w["id"]):
            dzien_kursu = odczyt.data("dzien_kursu", w["dzien_kursu"])
        if dzien_kursu is None:
            # Zły dzień jest już odmową wiersza; kurs bez własnego dnia nie może dostać dnia z poprzedniego.
            continue
        yield _Kurs(
            z=Pochodzenie("maly_podatnik_kurs", _napis(w["id"])),
            cel=CEL_MALY_PODATNIK,
            waluta="EUR",
            w_walucie="PLN",
            na=_napis(w["rok"]),
            data_kursu=dzien_kursu.isoformat(),
            kurs=_napis(w["kurs"]),
            tabela=odczyt.tekst(w["tabela"]),
            data_publikacji=odczyt.tekst(w["data_publikacji"]),
            zrodlo=None,
            wpisano_ts=odczyt.tekst(w["wpisano_ts"]),
        )
    oss = [(_napis(w["dzien"]), _napis(w["kurs_pln"]), odczyt.tekst(w["zrodlo"])) for w in z.wiersze("oss_kurs_ebc")]
    dni = frozenset(date.fromisoformat(dzien) for dzien, _, _ in oss)
    for dzien, kurs_pln, zrodlo in oss:
        yield _Kurs(
            z=Pochodzenie("oss_kurs_ebc", dzien),
            cel=CEL_OSS,
            waluta="EUR",
            w_walucie="PLN",
            na=_na_oss(date.fromisoformat(dzien), dni).isoformat(),
            data_kursu=dzien,
            kurs=kurs_pln,
            tabela=None,
            data_publikacji=None,
            zrodlo=zrodlo,
        )


def _na_oss(dzien: date, dni: frozenset[date]) -> date:
    """Dzień, do którego odnosi się kurs OSS.

    Gdy na koniec kwartału nie ma wiersza, kurs z pierwszej publikacji najwyżej 7 dni po nim odnosi się
    do tego końca. Gdy wiersz na koniec kwartału jest, żaden późniejszy nie przesuwa się. Pozostałe kursy
    odnoszą się do swojego dnia.
    """
    for koniec in (_koniec_kwartalu(dzien), _koniec_kwartalu(_poczatek_kwartalu(dzien) - timedelta(days=1))):
        if dzien == koniec:
            return koniec
        if koniec in dni or not koniec < dzien <= koniec + timedelta(days=7):
            continue
        if not any(koniec < d < dzien for d in dni):
            return koniec
    return dzien


def _poczatek_kwartalu(dzien: date) -> date:
    return date(dzien.year, 3 * ((dzien.month - 1) // 3) + 1, 1)


def _koniec_kwartalu(dzien: date) -> date:
    miesiac = _poczatek_kwartalu(dzien).month + 2
    return date(dzien.year, miesiac, calendar.monthrange(dzien.year, miesiac)[1])


def _ustawienia(z: Zrodlo, c: Cel) -> None:
    los = _losy()
    dane = dict(_splaszcz(z.konfiguracja))
    _pracodawcy(dane, c)
    for klucz, wartosc in dane.items():
        if klucz in _OSOBNO or klucz == _FORMA_KONFIGU:
            continue
        zrodlo = (Pochodzenie("config", klucz),)
        wpis = los.get(klucz)
        if wpis is None:
            c.odmowa(
                "przeniesienie.nieznany_klucz",
                zrodlo,
                f"Klucz {klucz} nie ma losu w los_konfiguracji.tsv.",
                "Dopisz klucz do los_konfiguracji.tsv z miejscem w nowym układzie.",
            )
        elif wpis.tabela in _TABELE_PODMIOTU:
            # Te klucze zapisuje `_podmiot` albo `_forma_prawna`, nie ustawienie.
            pass
        elif klucz in _KLUCZE_EMAILU:
            # E-mail bierze się z formy: obcy klucz formy nie trafia do bazy, więc dwa wiersze `firma.email` się nie zderzają.
            if klucz == _klucz_emailu_formy(z):
                _firmowy(z, c, klucz, wpis, wartosc, zrodlo)
        elif klucz in _KLUCZE_JSON_FIRMY:
            zapis = _zapis_json_firmy(z, c, klucz, zrodlo)
            if zapis is not None:
                _firmowy(z, c, klucz, wpis, zapis, zrodlo)
        elif wpis.los == "firma":
            _firmowy(z, c, klucz, wpis, wartosc, zrodlo)
        # Klucze `komputer` zostają w pliku, a `znika` nie wchodzą do bazy.


def _status_vat_z_configu(z: Zrodlo, c: Cel, wpis: date | None = None) -> None:
    """Status VAT z configu, gdy stara baza nie ma profilu VAT, bo wtedy config jest jedynym źródłem.

    Brak klucza i pusty napis znaczą to samo: właściciel nie podał statusu. Program nie zgaduje, więc pyta
    o wybór, a po nim status ma dzień z `rdzen.profil_vat_od`. Wartość spoza trzech statusów to odmowa,
    bo wpis w starym programie jest błędny i nowy układ go nie zna.
    Spółka z o.o. po wpisie przekształcenia ma status VAT od dnia wpisu, więc bierze go tylko
    `_spolka_po_przeksztalceniu`. Tu by powstały dwa okna od tego samego dnia.
    """
    if _ma_profil_vat(z):
        # Gdy stara baza ma profil VAT, jego okna już są w nowej bazie, a config to źródło zapasowe.
        return
    if _spolka_po_wpisie(z, wpis):
        return
    zrodlo = (Pochodzenie("config", _KLUCZ_STATUS_VAT),)
    liczba = c.liczba_odmow()
    wartosc: str | None = None
    with odczyt.konfiguracja(c, _KLUCZ_STATUS_VAT):
        wartosc = odczyt.tekst_konfiguracji(_KLUCZ_STATUS_VAT, _wartosc_konfiguracji(z, _KLUCZ_STATUS_VAT))
    if c.liczba_odmow() > liczba:
        # Zły typ statusu (lista, tabela, logiczna) to odmowa, a nie pytanie o pusty status.
        return
    if wartosc is not None and wartosc in _STATUSY_VAT:
        dzien = c.data("rdzen.profil_vat_od", zrodlo, "Od kiedy obowiązuje status VAT firmy?")
        if dzien is not None:
            c.wstaw("profil_vat", {"status": wartosc, "od": dzien.isoformat()}, zrodla=zrodlo)
        return
    if wartosc is None or wartosc == "":
        wybor = c.sprawa(
            "rdzen.profil_vat_status",
            zrodlo,
            "Jaki status VAT ma firma? Config nie podaje statusu.",
            tuple(sorted(_STATUSY_VAT)),
        )
        if wybor is None:
            return
        dzien = c.data("rdzen.profil_vat_od", zrodlo, "Od kiedy obowiązuje status VAT firmy?")
        if dzien is not None:
            c.wstaw("profil_vat", {"status": wybor, "od": dzien.isoformat()}, zrodla=zrodlo)
        return
    _odmowa_wartosci(c, zrodlo, _KLUCZ_STATUS_VAT, wartosc)


def _firmowy(
    z: Zrodlo, c: Cel, klucz: str, wpis: _Los, wartosc: object, zrodlo: tuple[Pochodzenie, ...]
) -> None:
    if wpis.tabela not in ("profil_vat", "ustawienie"):
        raise ValueError(f"Los {klucz} wskazuje tabelę {wpis.tabela}, której moduł rdzen nie zapisuje.")
    if klucz == _KLUCZ_STATUS_VAT:
        # Status VAT obsługuje `_status_vat_z_configu`, bo ma wybór, a nie tylko wartość.
        return
    if klucz == _KLUCZ_NAZWY_FIRMY:
        # Nazwa firmy nie ma w starej bazie daty, a `ustawienie` czyta ją bez sprawy. Dzień to
        # początek działalności z configu, który podmiot już niesie, więc nic nie zgadujemy.
        dzien = _data_konfiguracji(
            z,
            c,
            "dzialalnosc.data_rozpoczecia",
            zrodlo,
            "rdzen.firma_nazwa_od",
            "Od kiedy obowiązuje nazwa firmy?",
        )
    else:
        dzien = c.data(f"rdzen.{wpis.tabela}_od", zrodlo, f"Od kiedy obowiązuje {klucz}?")
    if dzien is None:
        return
    tekst = _tekst_wartosci(wartosc)
    if wpis.tabela == "ustawienie":
        c.wstaw(
            "ustawienie",
            {"klucz": wpis.kolumna, "wartosc": tekst, "od": dzien.isoformat()},
            zrodla=zrodlo,
        )
    else:
        c.wstaw("profil_vat", {wpis.kolumna: tekst, "od": dzien.isoformat()}, zrodla=zrodlo)


def _klucz_emailu_formy(z: Zrodlo) -> str:
    # Spółka z o.o. ma e-mail w `spolka.email`, pozostałe formy w `podatnik.email`.
    return "spolka.email" if _tekst_konfiguracji(z, "firma.forma_prawna") == "sp_zoo" else "podatnik.email"


def _zapis_json_firmy(z: Zrodlo, c: Cel, klucz: str, zrodlo: tuple[Pochodzenie, ...]) -> str | None:
    """Zapis `firma.adres` albo `firma.pkd` w kształcie, który czyta usługa firmy.

    Adres składa się z kluczy `[firma] siedziba_*`, PKD z `[firma] pkd`. Zwykły tekst `adres` ze starego configu
    nie jest źródłem. Brak albo zły kod to odmowa do uzupełnienia, a zapisu wtedy nie ma, więc nic nie zgadujemy.
    """
    if klucz == "firma.adres":
        return _adres_siedziby(z, c, zrodlo)
    return _pkd_firmy(z, c, zrodlo)


def _adres_siedziby(z: Zrodlo, c: Cel, zrodlo: tuple[Pochodzenie, ...]) -> str | None:
    pola = {pole: _czysty(_tekst_konfiguracji(z, f"firma.siedziba_{pole}")) for pole in (*_SIEDZIBA_WYMAGANE, *_SIEDZIBA_OPCJONALNE)}
    brak = [pole for pole in _SIEDZIBA_WYMAGANE if pola[pole] is None]
    if brak:
        c.odmowa(
            "rdzen.adres_siedziby_brak",
            zrodlo,
            "Config nie podaje adresu siedziby: " + ", ".join(f"siedziba_{pole}" for pole in brak)
            + ". Adres firmy nie przechodzi do nowej bazy.",
            "Uzupełnij klucze [firma] siedziba_* w starym configu i ponów przeniesienie.",
        )
        return None
    adres = AdresFirmy(
        kraj=_KRAJ_SIEDZIBY,
        wojewodztwo=pola["wojewodztwo"],
        powiat=pola["powiat"],
        gmina=pola["gmina"],
        miejscowosc=pola["miejscowosc"] or "",
        ulica=pola["ulica"],
        nr_domu=pola["nr_domu"] or "",
        nr_lokalu=pola["nr_lokalu"],
        kod_pocztowy=pola["kod_pocztowy"] or "",
    )
    return adres_do_json(adres)


def _pkd_firmy(z: Zrodlo, c: Cel, zrodlo: tuple[Pochodzenie, ...]) -> str | None:
    glowny = _czysty(_tekst_konfiguracji(z, "firma.pkd"))
    if glowny is None:
        c.odmowa(
            "rdzen.pkd_brak",
            zrodlo,
            "Config nie podaje kodu PKD firmy. Firma nie przechodzi do nowej bazy bez PKD.",
            "Dopisz pkd w sekcji [firma] starego configu i ponów przeniesienie.",
        )
        return None
    # Ten sam wzór co w formularzu firmy (NN.NN.L). Zły kod odmawia, zamiast wejść do bazy.
    if re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[A-Z]", glowny) is None:
        c.odmowa(
            "rdzen.pkd_bledny",
            zrodlo,
            f"Kod PKD {glowny!r} w configu nie ma postaci NN.NN.L.",
            "Popraw pkd w sekcji [firma] starego configu i ponów przeniesienie.",
        )
        return None
    return pkd_do_json(PkdFirmy(glowny=glowny, pozostale=()))


def _czysty(wartosc: str | None) -> str | None:
    if wartosc is None:
        return None
    return wartosc.strip() or None


def _ma_profil_vat(z: Zrodlo) -> bool:
    return any(True for _ in z.wiersze("profil_podatkowy")) or any(True for _ in z.wiersze("profil_vat_spolki"))


def _ma_profil_vat_spolki(z: Zrodlo) -> bool:
    return any(True for _ in z.wiersze("profil_vat_spolki"))


def _spolka_po_wpisie(z: Zrodlo, wpis: date | None) -> bool:
    """Spółka z o.o. po wpisie przekształcenia. Jej status VAT rozstrzyga `_spolka_po_przeksztalceniu`."""
    return wpis is not None and _tekst_konfiguracji(z, "firma.forma_prawna") == "sp_zoo"


def _pracodawcy(dane: Mapping[str, object], c: Cel) -> None:
    lista: list[str] | None = None
    with odczyt.konfiguracja(c, _NIP_PRACODAWCOW):
        lista = odczyt.lista_nip_konfiguracji(_NIP_PRACODAWCOW, dane.get(_NIP_PRACODAWCOW, []))
    brak: bool | None = None
    with odczyt.konfiguracja(c, _BRAK_PRACODAWCOW):
        brak = odczyt.bool_konfiguracji(_BRAK_PRACODAWCOW, dane.get(_BRAK_PRACODAWCOW, False))
    if lista is None or brak is None:
        # Zły typ jest już odmową z nazwą pola, więc nic nie zapisujemy.
        return
    # Pusta lista bez deklaracji brak_pracodawcow to brak danych, a nie deklaracja, więc nie daje wiersza.
    if not lista and not brak:
        return
    zrodla = (Pochodzenie("config", _NIP_PRACODAWCOW), Pochodzenie("config", _BRAK_PRACODAWCOW))
    dzien = c.data("rdzen.nip_pracodawcow_od", zrodla, "Od kiedy obowiązuje lista NIP pracodawców?")
    if dzien is None:
        return
    c.wstaw(
        "ustawienie",
        {
            "klucz": "kpir.nip_pracodawcow",
            "wartosc": ",".join(lista),
            "od": dzien.isoformat(),
        },
        zrodla=zrodla,
    )


def _forma_w_configu(z: Zrodlo, c: Cel) -> None:
    wartosc = dict(_splaszcz(z.konfiguracja)).get(_FORMA_KONFIGU)
    if wartosc is None:
        return
    zrodlo = (Pochodzenie("config", _FORMA_KONFIGU),)
    if wartosc == _FORMA_KARTA:
        _odmowa_karty(c, zrodlo)
    else:
        c.odmowa(
            "przeniesienie.nieznany_klucz",
            zrodlo,
            f"Klucz {_FORMA_KONFIGU} nie ma losu w los_konfiguracji.tsv.",
            "Dopisz klucz do los_konfiguracji.tsv z miejscem w nowym układzie.",
        )


def _wpis_przeksztalcenia(z: Zrodlo, c: Cel) -> date | None:
    """Dzień wpisu przekształcenia do KRS. `None`, gdy firma się nie przekształcała albo data jest zła (wtedy odmowa wiersza)."""
    wiersze = list(z.wiersze("przeksztalcenie"))
    if len(wiersze) > 1:
        raise ValueError("Stara tabela przeksztalcenie ma więcej niż jeden wiersz.")
    if not wiersze:
        return None
    wpis: date | None = None
    with wiersz_starej(c, "przeksztalcenie", wiersze[0]["id"]):
        wpis = odczyt.data("data_wpisu_krs", wiersze[0]["data_wpisu_krs"])
    return wpis


def _przytnij_do_wpisu(od: date, do: date | None, wpis: date | None) -> tuple[date, date | None] | None:
    """Okno JDG kończy się dzień przed wpisem KRS. `None`, gdy okno zaczyna się w dniu wpisu albo później."""
    if wpis is None:
        return od, do
    if od >= wpis:
        return None
    if do is None or do >= wpis:
        return od, wpis - timedelta(days=1)
    return od, do


def _profile(z: Zrodlo, c: Cel, wpis: date | None) -> None:
    podatkowe = _poprawne(c, "profil_podatkowy", z.wiersze("profil_podatkowy"))
    spolki = _poprawne(c, "profil_vat_spolki", z.wiersze("profil_vat_spolki"))
    okna = [_okno(w) for w in (*podatkowe, *spolki)]
    if _nakladaja_sie(okna):
        zrodla = tuple(Pochodzenie("profil_podatkowy", _napis(w["id"])) for w in podatkowe) + tuple(
            Pochodzenie("profil_vat_spolki", _napis(w["id"])) for w in spolki
        )
        c.odmowa(
            "rdzen.profil_vat_naklada_sie",
            zrodla,
            "Okresy profilu podatkowego i kartoteki VAT spółki się nakładają.",
            "Usuń nakładający się okres w jednej ze starych kartotek i ponów przeniesienie.",
        )
        return
    _ostrzez_puste_wylaczenia(c, podatkowe)
    zmiany = _zmiany_statusu(z, c)
    przyciete = _przyciete_profile(c, podatkowe, wpis)
    okna_vat = [okno for _, okno in przyciete] + [_okno(w) for w in spolki]
    # Zmiana statusu poza każdym oknem nie ma gdzie wejść, więc nie wolno jej po cichu zgubić.
    for zmiana in zmiany:
        if not any(od <= zmiana.dzien and (do is None or zmiana.dzien <= do) for od, do in okna_vat):
            c.odmowa(
                "rdzen.status_vat_zmiana",
                (zmiana.z,),
                f"Zmiana statusu VAT od {zmiana.dzien.isoformat()} nie trafia w żadne okno profilu VAT.",
                "Popraw datę zmiany albo okno profilu w starym programie i ponów przeniesienie.",
            )
    for w, okno in przyciete:
        with wiersz_starej(c, "profil_podatkowy", w["id"]):
            if not _profil_podatkowy(c, w, zmiany, okno):
                return
    for w in spolki:
        with wiersz_starej(c, "profil_vat_spolki", w["id"]):
            _profil_vat_spolki(c, w, zmiany)


def _ostrzez_puste_wylaczenia(c: Cel, podatkowe: tuple[_Wiersz, ...]) -> None:
    """Pusty napis to w starym programie odpowiedź „brak wyłączeń”, a NULL to brak odpowiedzi.

    Nowa baza nie przyjmuje tej odpowiedzi, więc każdy profil z pustym napisem idzie do ostrzeżenia.
    NULL niczego nie wymaga.
    """
    puste = [w for w in podatkowe if w["wylaczenia_art113"] is not None and _pusta(w["wylaczenia_art113"])]
    if not puste:
        return
    zwolnione = sum(1 for w in puste if _napis(w["status_vat"]) == "zwolniony")
    opis = (
        f"Profile z pustą odpowiedzią o wyłączenia z art. 113 ust. 13 (brak wyłączeń): {len(puste)}. "
        "Ta odpowiedź nie przechodzi do nowej bazy."
    )
    if zwolnione:
        opis += " Przy statusie zwolniony nowy program o nią pyta, więc podaj ją ponownie w profilu podatkowym."
    if zwolnione < len(puste):
        opis += " Przy innym statusie nowy program o nią nie pyta, więc nie trzeba jej podawać."
    c.ostrzezenie("przeniesienie.wylaczenia_art113_pusta", "profil_podatkowy", len(puste), opis)


def _przyciete_profile(
    c: Cel, podatkowe: tuple[_Wiersz, ...], wpis: date | None
) -> list[tuple[_Wiersz, tuple[date, date | None]]]:
    """Okna profili JDG przycięte do wpisu KRS. Profil od dnia wpisu nie należy już do JDG, więc dostaje odmowę."""
    wynik: list[tuple[_Wiersz, tuple[date, date | None]]] = []
    for w in podatkowe:
        od, do = _okno(w)
        okno = _przytnij_do_wpisu(od, do, wpis)
        if okno is None:
            c.odmowa(
                "rdzen.profil_po_przeksztalceniu",
                (Pochodzenie("profil_podatkowy", _napis(w["id"])),),
                f"Profil JDG od {od.isoformat()} zaczyna się po wpisie przekształcenia.",
                "Popraw datę profilu albo wpis przekształcenia w starym programie i ponów przeniesienie.",
            )
            continue
        wynik.append((w, okno))
    return wynik


def _profil_podatkowy(
    c: Cel, w: _Wiersz, zmiany: tuple[_ZmianaStatusu, ...], okno: tuple[date, date | None]
) -> bool:
    """Przenosi jeden stary profil w oknie `okno` (już przyciętym do wpisu). Zwraca `False`, gdy to karta."""
    z = (Pochodzenie("profil_podatkowy", _napis(w["id"])),)
    forma = _napis(w["forma_opodatkowania"])
    if forma == _FORMA_KARTA:
        _odmowa_karty(c, z)
        return False
    od, do = okno
    for pole, modul in _ODPOWIEDZI_MODULU:
        if not _pusta(w[pole]):
            _odmowa_modulu(c, z, pole, w[pole], modul)
    zaliczki = odczyt.tekst(w["zaliczki_sposob"])
    wplaty = _napis(w["wplaty_ryczaltu"])
    if forma not in _FORMY_PIT:
        _odmowa_wartosci(c, z, "forma_opodatkowania", forma)
    elif zaliczki is not None and zaliczki not in _SPOSOBY_ZALICZEK:
        _odmowa_wartosci(c, z, "zaliczki_sposob", zaliczki)
    elif wplaty != _WPLATY_RYCZALTU_DOMYSLNE and forma != _FORMA_RYCZALT:
        _odmowa_modulu(c, z, "wplaty_ryczaltu", wplaty, _MODUL_RYCZALTU)
    elif wplaty == _WPLATY_RYCZALTU_KWARTALNE and zaliczki not in (None, _ZALICZKI_KWARTALNE):
        c.odmowa(
            "rdzen.wplaty_ryczaltu_sprzeczne",
            z,
            f"Ryczałt ma wpłaty kwartalne, a zaliczki „{zaliczki}”. Profil PIT ma na sposób jedno pole.",
            "Popraw jedną z tych odpowiedzi w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
        )
    else:
        pit: dict[str, SqlWartosc] = {
            "forma": _FORMY_PIT[forma],
            "zaliczki": _zaliczki_profilu(wplaty, zaliczki),
            "od": od.isoformat(),
            "do": None if do is None else do.isoformat(),
        }
        utworzono = _czas_zapisu(c, z, w["utworzono_ts"])
        if utworzono is not None:
            pit["utworzono"] = utworzono
        c.wstaw("profil_pit", pit, zrodla=z)
    for pasmo in _rozetnij_status(od, do, _napis(w["status_vat"]), z, zmiany):
        _wstaw_vat(
            c,
            pasmo,
            czestotliwosc=odczyt.tekst(w["czestotliwosc_jpk"]),
            metoda=_flaga("metoda_kasowa", w["metoda_kasowa"]),
            podstawa=None,
        )
    c.wstaw(
        "profil_urzad",
        {
            "kod": _napis(w["kod_urzedu_skarbowego"]),
            "nazwa": odczyt.tekst(w["nazwa_urzedu"]),
            "adres": odczyt.tekst(w["adres_urzedu"]),
            "nip": odczyt.tekst(w["nip_urzedu"]),
            "od": od.isoformat(),
            "do": None if do is None else do.isoformat(),
        },
        zrodla=z,
    )
    return True


def _profil_vat_spolki(c: Cel, w: _Wiersz, zmiany: tuple[_ZmianaStatusu, ...]) -> None:
    z = (Pochodzenie("profil_vat_spolki", _napis(w["id"])),)
    utworzono = _czas_zapisu(c, z, w["utworzono"])
    for okno in _rozetnij_status(*_okno(w), _napis(w["status_vat"]), z, zmiany):
        _wstaw_vat(
            c,
            okno,
            czestotliwosc=odczyt.tekst(w["czestotliwosc_jpk"]),
            metoda=_flaga("metoda_kasowa", w["metoda_kasowa"]),
            podstawa=odczyt.tekst(w["podstawa"]),
            utworzono=utworzono,
        )


def _rozetnij_status(
    od: date,
    do: date | None,
    status: str,
    zrodla: tuple[Pochodzenie, ...],
    zmiany: tuple[_ZmianaStatusu, ...],
) -> tuple[_OknoVat, ...]:
    """Dzieli okno VAT w dniu każdej zmiany statusu, która w nim wypada.

    Od dnia zmiany okno ma nowy status i źródło zmiany, a część przed nią zostaje ze starym statusem.
    """
    okna = [_OknoVat(od, do, status, zrodla)]
    for zmiana in zmiany:
        if zmiana.dzien < od or (do is not None and zmiana.dzien > do):
            continue
        numer = next(
            i
            for i, okno in enumerate(okna)
            if okno.od <= zmiana.dzien and (okno.do is None or zmiana.dzien <= okno.do)
        )
        czesc = okna[numer]
        zrodla_zmiany = (*czesc.zrodla, zmiana.z)
        if czesc.od == zmiana.dzien:
            okna[numer] = replace(czesc, status=zmiana.status, zrodla=zrodla_zmiany)
        else:
            okna[numer : numer + 1] = [
                replace(czesc, do=zmiana.dzien - timedelta(days=1)),
                _OknoVat(zmiana.dzien, czesc.do, zmiana.status, zrodla_zmiany),
            ]
    return tuple(okna)


def _wstaw_vat(
    c: Cel,
    okno: _OknoVat,
    *,
    czestotliwosc: str | None,
    metoda: int | None,
    podstawa: str | None,
    utworzono: str | None = None,
) -> None:
    if okno.status not in _STATUSY_VAT:
        _odmowa_wartosci(c, okno.zrodla, "status_vat", okno.status)
    elif czestotliwosc is not None and czestotliwosc not in _CZESTOTLIWOSCI_JPK:
        _odmowa_wartosci(c, okno.zrodla, "czestotliwosc_jpk", czestotliwosc)
    else:
        c.wstaw(
            "profil_vat",
            {
                "status": okno.status,
                "czestotliwosc_jpk": czestotliwosc,
                "metoda_kasowa": metoda,
                "podstawa": podstawa,
                "od": okno.od.isoformat(),
                "do": None if okno.do is None else okno.do.isoformat(),
                **({} if utworzono is None else {"utworzono": utworzono}),
            },
            zrodla=okno.zrodla,
        )


def _od(w: _Wiersz) -> str:
    return _napis(w["obowiazuje_od"])


def _do(w: _Wiersz) -> str | None:
    return odczyt.tekst(w["obowiazuje_do"]) or None


def _okno(w: _Wiersz) -> tuple[date, date | None]:
    do = _do(w)
    return odczyt.data("obowiazuje_od", w["obowiazuje_od"]), None if do is None else odczyt.data("obowiazuje_do", do)


def _okno_dobre(w: _Wiersz) -> tuple[date, date | None] | None:
    """Okno wiersza albo `None`, gdy data jest zła. Odmowę zgłasza `_poprawne`, więc tu nie zgłasza się drugiej."""
    try:
        return _okno(w)
    except odczyt.ZlaWartosc:
        return None


def _poprawne(c: Cel, tabela: str, wiersze: Iterable[_Wiersz]) -> tuple[_Wiersz, ...]:
    """Wiersze z poprawnym oknem. Zły wiersz dostaje odmowę z tabelą i numerem i nie idzie dalej."""
    wynik: list[_Wiersz] = []
    for w in wiersze:
        with wiersz_starej(c, tabela, w["id"]):
            _okno(w)
            wynik.append(w)
    return tuple(wynik)


def _nakladaja_sie(okna: list[tuple[date, date | None]]) -> bool:
    for i, (od, do) in enumerate(okna):
        for od_innego, do_innego in okna[i + 1 :]:
            if od <= (do_innego or date.max) and od_innego <= (do or date.max):
                return True
    return False


def _flaga(pole: str, wartosc: int | float | str | bytes | None) -> int | None:
    # Stara baza ma CHECK IN (0, 1) na tych flagach (migracje 0163, 0362, 0480), więc inna wartość tu nie dojdzie.
    if wartosc is None:
        return None
    if isinstance(wartosc, int | float) and wartosc in (0, 1):
        return int(wartosc)
    raise odczyt.ZlaWartosc(pole, wartosc, "0 albo 1")


def _odmowa_karty(c: Cel, z: tuple[Pochodzenie, ...]) -> None:
    c.odmowa(
        "rdzen.karta_podatkowa",
        z,
        "Program nie prowadzi karty podatkowej.",
        "Rozliczaj kartę poza programem. Gdy firma przejdzie na inną formę opodatkowania, załóż ją z tą formą.",
    )


def _odmowa_wartosci(c: Cel, z: tuple[Pochodzenie, ...], pole: str, wartosc: object) -> None:
    c.odmowa(
        "rdzen.wartosc_nieznana",
        z,
        f"Pole {pole} ma wartość „{wartosc}”, której nowy układ nie zna.",
        "Zgłoś tę wartość do planu i ponów przeniesienie. Stary plik zostaje bez zmian.",
    )


def _odmowa_modulu(c: Cel, z: tuple[Pochodzenie, ...], pole: str, wartosc: object, modul: str) -> None:
    c.odmowa(
        "rdzen.odpowiedz_modulu",
        z,
        f"Odpowiedź {pole} ma wartość „{wartosc}”. Obsłuży ją moduł {modul}, który nie jest jeszcze gotowy.",
        f"Przenieś ten profil po gotowości modułu {modul}. Stary plik zostaje bez zmian.",
    )


def _pusta(wartosc: object) -> bool:
    return wartosc is None or str(wartosc).strip() == ""


def _zaliczki_profilu(wplaty: str, zaliczki: str | None) -> str | None:
    # Ryczałt zapisuje swój sposób wpłat w tym samym polu co zaliczki, więc kwartalny sposób go zastępuje.
    if wplaty == _WPLATY_RYCZALTU_KWARTALNE:
        return _ZALICZKI_KWARTALNE
    return zaliczki


def _losy() -> dict[str, _Los]:
    wynik: dict[str, _Los] = {}
    for linia in LOS_KONFIGURACJI.read_text(encoding="utf-8").splitlines()[1:]:
        klucz, los, tabela, kolumna, _powod = linia.split("\t")
        wynik[klucz] = _Los(los=los, tabela=tabela, kolumna=kolumna)
    return wynik


def _splaszcz(dane: Mapping[str, object], przedrostek: str = "") -> Iterator[tuple[str, object]]:
    for klucz, wartosc in dane.items():
        pelny = f"{przedrostek}.{klucz}" if przedrostek else klucz
        if isinstance(wartosc, Mapping):
            yield from _splaszcz(wartosc, pelny)
        else:
            yield pelny, wartosc


def _tekst_wartosci(wartosc: object) -> str:
    if isinstance(wartosc, bool):
        return "true" if wartosc else "false"
    if isinstance(wartosc, list):
        return ",".join(str(element) for element in wartosc)
    return str(wartosc)


def _napis(wartosc: object) -> str:
    # Tekst zapisany jako BLOB wraca z bazy jako bajty, a `str` pokazałby go jako `b'...'`.
    if isinstance(wartosc, bytes):
        return wartosc.decode("utf-8")
    return str(wartosc)


def _tekst_konfiguracji(z: Zrodlo, klucz: str) -> str | None:
    """Wartość z configu jako tekst. Data zapisana w TOML jako data wraca jako RRRR-MM-DD."""
    wartosc: object = z.konfiguracja
    for czesc in klucz.split("."):
        if not isinstance(wartosc, Mapping) or czesc not in wartosc:
            return None
        wartosc = wartosc[czesc]
    if isinstance(wartosc, date):
        return wartosc.isoformat()
    if isinstance(wartosc, bool):
        return "true" if wartosc else "false"
    if isinstance(wartosc, str | int | float):
        return str(wartosc)
    return None


def _wartosc_konfiguracji(z: Zrodlo, klucz: str) -> object:
    """Surowa wartość klucza configu (po kropkach) bez konwersji, albo `None`, gdy klucza nie ma."""
    wartosc: object = z.konfiguracja
    for czesc in klucz.split("."):
        if not isinstance(wartosc, Mapping) or czesc not in wartosc:
            return None
        wartosc = wartosc[czesc]
    return wartosc


def _data_konfiguracji(
    z: Zrodlo, c: Cel, klucz: str, zrodla: tuple[Pochodzenie, ...], kod: str, opis: str
) -> date | None:
    # Brak daty w configu to pytanie do użytkownika, bo program nie zgaduje dnia początku.
    surowa = _wartosc_konfiguracji(z, klucz)
    if surowa is None:
        return c.data(kod, zrodla, opis)
    with odczyt.konfiguracja(c, klucz):
        return odczyt.data_konfiguracji(klucz, surowa)
    return None


def _jedna(c: Cel, zrodla: tuple[Pochodzenie, ...], klucz: str, pole: str, wartosci: Iterable[_T | None]) -> _T | None:
    # Jeden kontrahent ma jedną wartość pola. Stara baza nie wymusza jednego wiersza na identyfikator,
    # więc różne wartości to sprzeczne dane: odmowa z wierszami, a kontrahent nie wchodzi.
    rozne = {wartosc for wartosc in wartosci if wartosc is not None}
    if len(rozne) > 1:
        c.odmowa(
            "rdzen.kontrahent_sprzeczny",
            zrodla,
            f"Kontrahent {klucz} ma różne wartości pola {pole} w starych tabelach: {', '.join(sorted(map(str, rozne)))}. Nie wiadomo, która jest prawdziwa.",
            "Popraw kontrahenta w starym programie, tak by jeden wpis miał jedną wartość, i ponów przeniesienie. Stary plik zostaje bez zmian.",
        )
        return None
    return next(iter(rozne), None)


def _czas_zapisu(c: Cel, zrodla: tuple[Pochodzenie, ...], wartosc: object) -> str | None:
    """Czas zapisu bez przeliczenia, bo stara baza zapisuje go już w UTC. Inny kształt to odmowa, nie zgadywanie."""
    tekst = odczyt.tekst(wartosc)
    if tekst is not None and _CZAS_UTC.fullmatch(tekst):
        return tekst
    c.odmowa(
        "przeniesienie.zapis_odrzucony",
        zrodla,
        f"Czas zapisu {tekst!r} nie jest w UTC z milisekundami.",
        "Popraw wiersz w starym programie.",
    )
    return None


def _podmiot(z: Zrodlo, c: Cel) -> None:
    wiersze = list(z.wiersze("podmiot"))
    if not wiersze:
        # Bez wiersza starej tabeli nie ma firmy do przeniesienia, a kontrola gotowości to zgłosi.
        return
    if len(wiersze) > 1:
        raise ValueError("Stara tabela podmiot ma więcej niż jeden wiersz.")
    w = wiersze[0]
    zrodla = (Pochodzenie("podmiot", _napis(w["id"])),)
    nip_surowy = _wartosc_konfiguracji(z, "firma.nip")
    nip: str | None = None
    with odczyt.konfiguracja(c, "firma.nip"):
        nip = odczyt.nip_konfiguracji("firma.nip", nip_surowy)
    if nip_surowy is not None and nip is None:
        # Zły NIP jest już odmową w `konfiguracja`, więc podmiot nie powstaje.
        return
    if nip is None:
        c.odmowa(
            "rdzen.podmiot_bez_nip",
            (*zrodla, Pochodzenie("config", "firma.nip")),
            "Config nie podaje NIP firmy, a podmiot bez NIP nie powstaje.",
            "Dopisz firma.nip do config.toml i uruchom przeniesienie od nowa.",
        )
        return
    dzien = _data_konfiguracji(
        z,
        c,
        "dzialalnosc.data_rozpoczecia",
        zrodla,
        "rdzen.podmiot_data_rozpoczecia",
        "Od kiedy firma prowadzi działalność?",
    )
    if dzien is None:
        return
    zakonczenie_surowe = _wartosc_konfiguracji(z, "dzialalnosc.data_zakonczenia")
    data_zakonczenia: date | None = None
    with odczyt.konfiguracja(c, "dzialalnosc.data_zakonczenia"):
        data_zakonczenia = odczyt.data_konfiguracji("dzialalnosc.data_zakonczenia", zakonczenie_surowe)
    if zakonczenie_surowe is not None and data_zakonczenia is None:
        # Zła data zakończenia jest już odmową, więc podmiot nie powstaje.
        return
    utworzono = _czas_zapisu(c, zrodla, w["utworzono_ts"])
    if utworzono is None:
        return
    liczba = c.liczba_odmow()
    regon: str | None = None
    with odczyt.konfiguracja(c, "firma.regon"):
        regon = odczyt.tekst_konfiguracji("firma.regon", _wartosc_konfiguracji(z, "firma.regon"))
    krs: str | None = None
    with odczyt.konfiguracja(c, "spolka.krs"):
        krs = odczyt.tekst_konfiguracji("spolka.krs", _wartosc_konfiguracji(z, "spolka.krs"))
    if c.liczba_odmow() > liczba:
        # Zły typ regonu albo KRS jest już odmową, więc podmiot nie powstaje.
        return
    # Nazwa z dawnego podmiotu nie ma kolumny w podmiot; firma.nazwa idzie do ustawienia.
    c.wstaw(
        "podmiot",
        {
            "nip": nip,
            "regon": regon,
            "krs": krs,
            "data_rozpoczecia": dzien.isoformat(),
            "data_zakonczenia": None if data_zakonczenia is None else data_zakonczenia.isoformat(),
            "utworzono": utworzono,
        },
        zrodla=zrodla,
        id=odczyt.calkowita("id", w["id"]),
    )
    # Odpowiedź o wcześniejszej działalności dotyczy roku rozpoczęcia, więc bierze go z tej samej daty firmy.
    _wczesniejsza_dzialalnosc(z, c, dzien.year)


# Forma z configu (jak w `FORMY_PRAWNE`) na kod tabeli `forma_prawna`. Inna wartość to odmowa, nie błąd CHECK.
_FORMY_PRAWNE: dict[str, str] = {"jdg": "JDG", "sp_cywilna": "SPOLKA_CYWILNA", "sp_zoo": "SPOLKA_ZOO"}


@dataclass(frozen=True, slots=True)
class _OknoFormy:
    """Okno jednej formy prawnej. Z niego powstaje wiersz `forma_prawna`, gdy księga jest ustalona."""

    forma: Forma
    opodatkowanie: Opodatkowanie | None
    od: date
    do: date | None
    zrodla: tuple[Pochodzenie, ...]
    id_nowe: int | None


def _ksiegi_z(zbior: tuple[Cechy, ...], forma: Forma, opodatkowanie: Opodatkowanie | None) -> set[Ksiega]:
    return {c.ksiega for c in zbior if c.forma is forma and (opodatkowanie is None or c.opodatkowanie is opodatkowanie)}


def _zachodzi(od: date, do: date | None, od_okna: date, do_okna: date | None) -> bool:
    return od <= (do_okna or date.max) and od_okna <= (do or date.max)


def _opodatkowanie_spolki(forma: Forma) -> Opodatkowanie | None:
    # Spółka cywilna nie płaci podatku sama, więc jej opodatkowanie to wspólnicy. Spółka z o.o. ma CIT z profilu CIT.
    return Opodatkowanie.U_WSPOLNIKOW if forma is Forma.SPOLKA_CYWILNA else None


def _okres_wspolnika(w: _Wiersz) -> tuple[date, date | None]:
    """Okres udziału wspólnika ze starej bazy. Brak początku (NULL sprzed migracji 0281) to zła wartość, a nie pusty okres."""
    od = odczyt.data("obowiazuje_od", w["obowiazuje_od"])
    do = None if w["obowiazuje_do"] is None else odczyt.data("obowiazuje_do", w["obowiazuje_do"])
    return od, do


def _ksiegi_okna(okno: _OknoFormy, z: Zrodlo, c: Cel) -> tuple[Ksiega, ...]:
    """Księgi, które dopuszcza `DOPUSZCZALNE` dla formy i opodatkowania okna.

    Spółka cywilna zawęża je do ksiąg, które dopuszczają wszyscy wspólnicy żyjący w oknie (`DOPUSZCZALNE_WSPOLNIKA`).
    """
    dozwolone = _ksiegi_z(DOPUSZCZALNE, okno.forma, okno.opodatkowanie)
    if okno.forma is Forma.SPOLKA_CYWILNA:
        for w in z.wiersze("wspolnik_spolki"):
            okres: tuple[date, date | None] | None = None
            with wiersz_starej(c, "wspolnik_spolki", w["id"]):
                okres = _okres_wspolnika(w)
            if okres is None:
                # Odmowa wspólnika jest już w `c`, więc bez jego okresu księgi zawęża się tylko znanymi wspólnikami.
                continue
            od, do = okres
            if not _zachodzi(od, do, okno.od, okno.do):
                continue
            opodatkowanie = _FORMY_PIT.get(_napis(w["forma_opodatkowania"]))
            if opodatkowanie is None:
                # Nieznaną formę wspólnika odmawia `_wspolnicy`, więc tu nie zawęża się niczym.
                continue
            dozwolone &= _ksiegi_z(DOPUSZCZALNE_WSPOLNIKA, Forma.SPOLKA_CYWILNA, Opodatkowanie[opodatkowanie])
    return tuple(k for k in Ksiega if k in dozwolone)


def _okna_jdg(z: Zrodlo, c: Cel, wpis: date | None) -> list[_OknoFormy]:
    """Okna JDG z profili podatkowych. Okno formy nie dzieli się na zmianę VAT, bo `DOPUSZCZALNE` od VAT nie zależy.
    Dzieli się na zmianę opodatkowania, bo od niego zależy księga.

    JDG nie prowadzi ksiąg od dnia przed wpisem przekształcenia, więc jej okno kończy się tam.
    """
    okna: list[_OknoFormy] = []
    for w in sorted(z.wiersze("profil_podatkowy"), key=_od):
        with wiersz_starej(c, "profil_podatkowy", w["id"]):
            opodatkowanie = _FORMY_PIT.get(_napis(w["forma_opodatkowania"]))
            if opodatkowanie is None:
                # Kartę i obce formy odmawia `_profil_podatkowy`, więc okna z nich nie ma.
                continue
            okno_wiersza = _okno_dobre(w)
            if okno_wiersza is None:
                # Zła data jest już odmową z `_profile`, więc okna nie ma i drugiej odmowy nie ma.
                continue
            przyciete = _przytnij_do_wpisu(*okno_wiersza, wpis)
            if przyciete is None:
                # Odmowa profilu po wpisie jest w `_przyciete_profile`, tu okna po prostu nie ma.
                continue
            od, do = przyciete
            zrodlo = Pochodzenie("profil_podatkowy", _napis(w["id"]))
            poprzednie = okna[-1] if okna else None
            if poprzednie is not None and poprzednie.opodatkowanie is Opodatkowanie[opodatkowanie] and poprzednie.do == od - timedelta(days=1):
                # Zmiana VAT albo metody w tym samym opodatkowaniu nie dzieli okna formy.
                okna[-1] = replace(poprzednie, do=do, zrodla=(*poprzednie.zrodla, zrodlo))
            else:
                okna.append(_OknoFormy(Forma.JDG, Opodatkowanie[opodatkowanie], od, do, (zrodlo,), None))
    return okna


def _spolka_po_przeksztalceniu(c: Cel, z: Zrodlo, zrodla: tuple[Pochodzenie, ...], wpis: date) -> None:
    """Cechy spółki z o.o., których stara JDG nie ma: status CIT, zaliczki CIT, status VAT i JPK.

    Każda to sprawa z wyborem, a nie domysł. Dopóki użytkownik nie wybierze, przeniesienie się nie ukończy.
    Status CIT ryczałtu nie ma zaliczek, a pozostałe statusy mają zaliczki miesięczne albo kwartalne.
    Status VAT ma jedną drogę: kartoteka VAT spółki, jeśli stara baza ją ma, a inaczej config albo wybór.
    Kartoteka ma już okna z JPK, więc wtedy o VAT się nie pyta i nic o VAT nie wstawia.
    """
    cit = c.sprawa(
        "rdzen.cit_status_przeksztalcenie",
        zrodla,
        "Jaki status CIT ma spółka od wpisu do KRS? Bez wyboru przeniesienie nie zapisze profilu CIT spółki.",
        _STATUSY_CIT,
    )
    if cit is not None:
        zaliczki: str | None = None
        if cit != "ryczalt":
            zaliczki = c.sprawa(
                "rdzen.cit_zaliczki_przeksztalcenie",
                zrodla,
                "Jak spółka płaci zaliczki CIT? Bez wyboru przeniesienie nie zapisze profilu CIT spółki.",
                _ZALICZKI_CIT,
            )
        if zaliczki is not None or cit == "ryczalt":
            c.wstaw(
                "profil_cit",
                {
                    "status": cit,
                    "zaliczki": zaliczki,
                    # Źródłem jest odpowiedź użytkownika, bo stara JDG nie ma profilu CIT spółki.
                    "podstawa": "wybór przy przeniesieniu: rdzen.cit_status_przeksztalcenie",
                    "od": wpis.isoformat(),
                    "do": None,
                },
                zrodla=zrodla,
            )
    if _ma_profil_vat_spolki(z):
        # Kartoteka VAT spółki ma okna z już w nowej bazie. Pytanie i drugie okno od wpisu by je nakładały.
        return
    vat = _status_vat_spolki(c, z, zrodla)
    if vat is None:
        return
    status, zrodla_vat = vat
    czestotliwosc: str | None = None
    if status == "czynny":
        czestotliwosc = c.sprawa(
            "rdzen.vat_czestotliwosc_przeksztalcenie",
            zrodla,
            "Jak często spółka składa JPK_VAT? Bez wyboru przeniesienie nie zapisze profilu VAT spółki.",
            _CZESTOTLIWOSCI_JPK_WYBOR,
        )
        if czestotliwosc is None:
            return
    c.wstaw(
        "profil_vat",
        {
            "status": status,
            "czestotliwosc_jpk": czestotliwosc,
            "metoda_kasowa": None,
            "podstawa": None,
            "od": wpis.isoformat(),
            "do": None,
        },
        zrodla=zrodla_vat,
    )


def _status_vat_spolki(
    c: Cel, z: Zrodlo, zrodla: tuple[Pochodzenie, ...]
) -> tuple[str, tuple[Pochodzenie, ...]] | None:
    """Status VAT spółki od wpisu: z configu, a bez niego z wyboru. `None`, gdy brak wyboru albo config jest zły.

    Config rozstrzyga sam, więc nie pyta o status drugi raz. Dzień to wpis, więc o datę nie pyta.
    """
    zrodlo_configu = Pochodzenie("config", _KLUCZ_STATUS_VAT)
    liczba = c.liczba_odmow()
    wartosc: str | None = None
    with odczyt.konfiguracja(c, _KLUCZ_STATUS_VAT):
        wartosc = odczyt.tekst_konfiguracji(_KLUCZ_STATUS_VAT, _wartosc_konfiguracji(z, _KLUCZ_STATUS_VAT))
    if c.liczba_odmow() > liczba:
        return None
    if wartosc is None or wartosc == "":
        wybor = c.sprawa(
            "rdzen.vat_status_przeksztalcenie",
            zrodla,
            "Jaki status VAT ma spółka od wpisu do KRS? Bez wyboru przeniesienie nie zapisze profilu VAT spółki.",
            _STATUSY_VAT_SPOLKI,
        )
        return None if wybor is None else (wybor, zrodla)
    if wartosc not in _STATUSY_VAT_SPOLKI:
        _odmowa_wartosci(c, (zrodlo_configu,), _KLUCZ_STATUS_VAT, wartosc)
        return None
    return wartosc, (*zrodla, zrodlo_configu)


_STATUSY_CIT = ("maly", "rozpoczynajacy", "pozostaly", "ryczalt")
_ZALICZKI_CIT = ("miesieczna", "kwartalna")
_STATUSY_VAT_SPOLKI = ("czynny", "zwolniony", "niezarejestrowany")
_CZESTOTLIWOSCI_JPK_WYBOR = ("miesieczna", "kwartalna")


def _forma_prawna(z: Zrodlo, c: Cel, wpis: date | None) -> None:
    forma_konfiguracji = _tekst_konfiguracji(z, "firma.forma_prawna")
    konfiguracja = (Pochodzenie("config", "firma.forma_prawna"),)
    if forma_konfiguracji is None:
        c.odmowa(
            "rdzen.forma_prawna_bez_configu",
            konfiguracja,
            "Config nie podaje formy prawnej firmy.",
            "Dopisz firma.forma_prawna do config.toml i uruchom przeniesienie od nowa.",
        )
        return
    nazwa = _FORMY_PRAWNE.get(forma_konfiguracji)
    if nazwa is None:
        c.odmowa(
            "rdzen.forma_prawna_nieznana",
            konfiguracja,
            f"Forma {forma_konfiguracji!r} nie jest jedną z form programu.",
            "Popraw firma.forma_prawna w config.toml.",
        )
        return
    forma = Forma[nazwa]
    wiersze = list(z.wiersze("przeksztalcenie"))
    okna: list[_OknoFormy] = []
    if wiersze:
        if wpis is None:
            # Zła data wpisu KRS jest już odmową wiersza, więc przekształcenie nie wchodzi, a okna spółki nie ma.
            return
        if forma is Forma.JDG:
            c.odmowa(
                "rdzen.przeksztalcenie_forma_jdg",
                konfiguracja,
                "Stara baza ma wpis przekształcenia, a config nadal podaje formę jdg.",
                "Wpisz w config.toml spółkę, na którą przekształcono JDG, i uruchom przeniesienie od nowa.",
            )
            return
        w = wiersze[0]
        zrodlo_wpisu = (Pochodzenie("przeksztalcenie", _napis(w["id"])),)
        # Dzień wpisu do KRS zaczyna okno spółki, a stara baza nie ma innej daty.
        okna.append(
            _OknoFormy(
                forma,
                _opodatkowanie_spolki(forma),
                wpis,
                None,
                zrodlo_wpisu,
                odczyt.calkowita("id", w["id"]),
            )
        )
        if forma is Forma.SPOLKA_ZOO:
            _spolka_po_przeksztalceniu(c, z, zrodlo_wpisu, wpis)
    okna_jdg = _okna_jdg(z, c, wpis) if forma is Forma.JDG or wpis is not None else []
    if not wiersze:
        # Start firmy pyta użytkownik jak dotychczas. Pierwsze okno profili dostaje pochodzenie z configu, więc odpowiedzi zostają.
        od = c.data("rdzen.forma_prawna_od", konfiguracja, "Od kiedy obowiązuje forma prawna firmy?")
        if od is None:
            return
        if okna_jdg:
            pierwsze = okna_jdg[0]
            if pierwsze.do is not None and od > pierwsze.do:
                # Okno od dnia po jego końcu dałoby od > do, a CHECK `"do" >= od` w forma_prawna odrzuciłby wstawienie.
                c.odmowa(
                    "rdzen.forma_prawna_od_po_oknie",
                    (*konfiguracja, *pierwsze.zrodla),
                    f"Forma prawna od {od.isoformat()} jest późniejsza niż koniec pierwszego okna JDG {pierwsze.do.isoformat()}. "
                    "Okno formy nie może zaczynać się po swoim końcu.",
                    "Popraw datę początku formy prawnej albo datę końca profilu podatkowego w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
                )
                return
            okna_jdg[0] = replace(pierwsze, od=od, zrodla=konfiguracja)
        else:
            okna_jdg = [_OknoFormy(forma, _opodatkowanie_spolki(forma), od, None, konfiguracja, None)]
    okna.extend(okna_jdg)
    for okno in okna:
        ksiegi = _ksiegi_okna(okno, z, c)
        if not ksiegi:
            c.odmowa(
                "rdzen.forma_ksiega_brak",
                okno.zrodla,
                f"Żadna księga nie pasuje do formy {okno.forma.name} od {okno.od.isoformat()} i do wspólników w tym okresie.",
                "Popraw opodatkowanie albo wspólników w starym programie i ponów przeniesienie.",
            )
            continue
        if len(ksiegi) == 1:
            ksiega = ksiegi[0]
        else:
            # Księgę wybiera użytkownik, bo stara baza nie zapisała, którą prowadziła firma. Pytanie jest raz na okno.
            wybor = c.sprawa(
                "rdzen.forma_prawna_ksiega",
                okno.zrodla,
                f"Która księga prowadzi firmę od {okno.od.isoformat()}?",
                tuple(k.name for k in ksiegi),
            )
            if wybor is None:
                continue
            ksiega = Ksiega[wybor]
        c.wstaw(
            "forma_prawna",
            {
                "forma": okno.forma.name,
                "ksiega": ksiega.name,
                "od": okno.od.isoformat(),
                "do": None if okno.do is None else okno.do.isoformat(),
            },
            zrodla=okno.zrodla,
            id=okno.id_nowe,
        )


def _osoby(z: Zrodlo, c: Cel) -> None:
    for w in z.wiersze("ubezpieczony"):
        with wiersz_starej(c, "ubezpieczony", w["id"]):
            zrodla = (Pochodzenie("ubezpieczony", _napis(w["id"])),)
            aktywny = odczyt.calkowita("aktywny", w["aktywny"])
            wycofano: str | None
            if aktywny == 1:
                wycofano = None
            elif aktywny == 0:
                # Stara baza zapisała tylko flagę, więc dzień wycofania podaje użytkownik.
                dzien = c.data("rdzen.osoba_wycofano", zrodla, "Od kiedy osoba nie jest w kartotece aktywna?")
                if dzien is None:
                    continue
                wycofano = dzien.isoformat()
            else:
                raise odczyt.ZlaWartosc("aktywny", aktywny, "0 albo 1")
            utworzono = _czas_zapisu(c, zrodla, w["utworzono_ts"])
            if utworzono is None:
                continue
            wiersz: dict[str, SqlWartosc] = {pole: odczyt.tekst(w[pole]) for pole in _OSOBA_TAKIE_SAME}
            # Osoba z PESEL ma datę urodzenia i płeć z numeru, bo stara kartoteka ich nie przenosi. Bez PESEL zostają puste.
            dane_pesel = None if wiersz["pesel"] is None else dane_z_pesel(str(wiersz["pesel"]))
            if dane_pesel is not None:
                wiersz["data_urodzenia"] = dane_pesel.data_urodzenia.isoformat()
                wiersz["kobieta"] = int(dane_pesel.kobieta)
            # Stare `prawo_emerytury_renty` i `stopien_niepelnosprawnosci` nie mają kolumny w osoba. Odtworzenie zwraca '0'.
            wiersz["wycofano"] = wycofano
            wiersz["utworzono"] = utworzono
            c.wstaw("osoba", wiersz, zrodla=zrodla, id=odczyt.calkowita("id", w["id"]))


def _umowy(z: Zrodlo, c: Cel) -> None:
    for w in z.wiersze("umowa"):
        with wiersz_starej(c, "umowa", w["id"]):
            # Dokument zachowuje numer starej bazy, więc `dokument_id` idzie bez zmiany. Brak dokumentu wykrywa dowód.
            c.wstaw(
                "umowa",
                {
                    "rodzaj": odczyt.tekst(w["rodzaj"]),
                    "nazwa": odczyt.tekst(w["nazwa"]),
                    "kontrahent": odczyt.tekst(w["kontrahent"]),
                    "numer": odczyt.tekst(w["numer"]),
                    "data_wygasniecia": odczyt.tekst(w["data_wygasniecia"]),
                    "bezterminowa": odczyt.calkowita("bezterminowa", w["bezterminowa"]),
                    "zamknieta_dnia": odczyt.tekst(w["zamknieta_dnia"]),
                    "uwagi": odczyt.tekst(w["uwagi"]),
                    "dokument_id": odczyt.calkowita_lub_brak("dokument_id", w["dokument_id"]),
                    "utworzono": na_utc(_napis(w["utworzono"]), _MIGRACJA_UTWORZONO_UMOWY),
                },
                zrodla=(Pochodzenie("umowa", _napis(w["id"])),),
                id=odczyt.calkowita("id", w["id"]),
            )


def _wspolnicy(z: Zrodlo, c: Cel) -> None:
    for w in z.wiersze("wspolnik_spolki"):
        with wiersz_starej(c, "wspolnik_spolki", w["id"]):
            zrodla = (Pochodzenie("wspolnik_spolki", _napis(w["id"])),)
            forma = _FORMY_PIT.get(_napis(w["forma_opodatkowania"]))
            if forma is None:
                _odmowa_wartosci(c, zrodla, "forma_opodatkowania", w["forma_opodatkowania"])
                continue
            utworzono = _czas_zapisu(c, zrodla, w["wpisano_ts"])
            if utworzono is None:
                continue
            od, do = _okres_wspolnika(w)
            nazwa = odczyt.tekst(w["nazwa"])
            # Wspólnik ma numer osoby, gdy jego nazwa jest imieniem i nazwiskiem dokładnie jednej osoby w kartotece.
            # Bez tego zeznanie i zapis składu nie znajdą okna. Dwie albo zero osób zostawiają numer pusty.
            osoby = c.osoby_o_nazwie(nazwa) if nazwa is not None else ()
            c.wstaw(
                "wspolnik",
                {
                    "nazwa": nazwa,
                    "osoba_id": osoby[0] if len(osoby) == 1 else None,
                    "udzial_licznik": odczyt.calkowita("udzial_licznik", w["udzial_licznik"]),
                    "udzial_mianownik": odczyt.calkowita("udzial_mianownik", w["udzial_mianownik"]),
                    "forma": forma,
                    "od": od.isoformat(),
                    "do": None if do is None else do.isoformat(),
                    "utworzono": utworzono,
                },
                zrodla=zrodla,
                id=odczyt.calkowita("id", w["id"]),
            )


def _okresy_zawieszenia(z: Zrodlo, c: Cel) -> None:
    for w in z.wiersze("okres_zawieszenia"):
        with wiersz_starej(c, "okres_zawieszenia", w["id"]):
            zrodla = (Pochodzenie("okres_zawieszenia", _napis(w["id"])),)
            utworzono = _czas_zapisu(c, zrodla, w["utworzono"])
            if utworzono is None:
                continue
            c.wstaw(
                "okres_zawieszenia",
                {
                    "rejestr": odczyt.tekst(w["rejestr"]),
                    "podstawa": odczyt.tekst(w["podstawa"]),
                    "od": odczyt.tekst(w["od"]),
                    "do": odczyt.tekst(w["do"]),
                    "utworzono": utworzono,
                    # Stara odpowiedź 0/1 albo brak. Kolumna nowej tabeli ma ten sam zbiór wartości.
                    "przychody_kasowo": _flaga("przychody_kasowe", w["przychody_kasowe"]),
                },
                zrodla=zrodla,
                id=odczyt.calkowita("id", w["id"]),
            )


@dataclass(frozen=True, slots=True)
class _KontrahentStary:
    z: Pochodzenie
    nip: str | None
    nazwa: str | None
    adres: str | None
    powiazany: int | None
    utworzono: str | None = None


def _kontrahenci(z: Zrodlo, c: Cel) -> None:
    """Jeden kontrahent na identyfikator. Wiersze z kontrahenci_cache i kontrahent_powiazany zlewają się w jeden."""
    grupy: dict[str, list[_KontrahentStary]] = {}
    for w in z.wiersze("kontrahenci_cache"):
        nip = odczyt.tekst(w["nip"])
        if nip is None or not _NIP.fullmatch(nip):
            # NIP jest kluczem wiersza kontrahenci_cache, więc on wskazuje wiersz w starej bazie.
            c.odmowa(
                "rdzen.nip_zly",
                (Pochodzenie("kontrahenci_cache", "" if nip is None else nip),),
                f"Wiersz kontrahenci_cache z kluczem nip {nip!r} ma NIP zły kształt. Kontrahent nie trafia do nowej bazy.",
                "Popraw NIP kontrahenta w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
            )
            continue
        grupy.setdefault(f"PL{nip}", []).append(
            _KontrahentStary(
                z=Pochodzenie("kontrahenci_cache", nip),
                nip=nip,
                nazwa=odczyt.tekst(w["nazwa"]),
                adres=odczyt.tekst(w["adres"]),
                powiazany=None,
            )
        )
    for w in z.wiersze("kontrahent_powiazany"):
        identyfikator = _napis(w["identyfikator"])
        nip_powiazany, klucz = _klucz_kontrahenta(identyfikator)
        zrodlo = Pochodzenie("kontrahent_powiazany", identyfikator)
        grupy.setdefault(klucz, []).append(
            _KontrahentStary(
                z=zrodlo,
                nip=nip_powiazany,
                nazwa=None,
                adres=None,
                powiazany=odczyt.calkowita_lub_brak("podmiot_powiazany", w["podmiot_powiazany"]),
                utworzono=_czas_zapisu(c, (zrodlo,), w["utworzono_ts"]),
            )
        )
    for klucz, grupa in grupy.items():
        zrodla = tuple(s.z for s in grupa)
        liczba_odmow = c.liczba_odmow()
        pola = {
            pole: _jedna(c, zrodla, klucz, pole, [getattr(s, pole) for s in grupa])
            for pole in ("nip", "nazwa", "adres", "powiazany")
        }
        if c.liczba_odmow() > liczba_odmow:
            # Sprzeczne dane tego kontrahenta są już odmową, więc jego wiersz nie powstaje.
            continue
        wiersz: dict[str, SqlWartosc] = {"identyfikator": klucz, **pola}
        czasy = [s.utworzono for s in grupa if s.utworzono is not None]
        if czasy:
            # Kontrahent ma jeden czas zapisu. Gdy powiązanie ma ich kilka, zostaje najwcześniejszy.
            wiersz["utworzono"] = min(czasy)
        c.wstaw("kontrahent", wiersz, zrodla=zrodla)


def _klucz_kontrahenta(tekst: str) -> tuple[str | None, str]:
    """NIP i identyfikator kontrahenta. Gołe NIP i PL z NIP dają identyfikator PL + NIP, inne zostają bez NIP."""
    if _NIP.fullmatch(tekst):
        return tekst, f"PL{tekst}"
    if _PL_NIP.fullmatch(tekst):
        return tekst[2:], tekst
    return None, tekst


# Rodzaje, które stara baza zapisywała inaczej niż nowy układ. Reszta przechodzi bez zmiany, o ile jest w RodzajWplaty.
_RODZAJE_WPLAT_ZMIENIONE: dict[str, str] = {
    "zaliczka_pit": "pit_zaliczka",
    "zaliczka_ryczaltu": "ryczalt",
    "doplata_z_zeznania": "pit_roczny",
    "odsetki_zaliczek_pit": "pit_zaliczka_odsetki",
    "zaliczka_cit": "cit_zaliczka",
    "zaliczka_pit4": "pit4",
    "zaliczka_pit8ar": "pit8ar",
    "skladka_zdrowotna": "zus_zdrowotna",
    "skladki_spoleczne_wlasciciela": "zus_spoleczne",
}
# Składka płatnika trafia do innego rodzaju w JDG niż w spółce, więc zależy od formy firmy z configu.
_SKLADKI_PLATNIKA = "skladki_zus_platnika"
_FORMY_SPOLEK = frozenset(("SPOLKA_CYWILNA", "SPOLKA_ZOO"))


def _wplaty(z: Zrodlo, c: Cel) -> None:
    forma_konfiguracji = _tekst_konfiguracji(z, "firma.forma_prawna")
    forma = None if forma_konfiguracji is None else _FORMY_PRAWNE.get(forma_konfiguracji)
    podmiot = _entity_podmiotu(z)
    for w in z.wiersze("wplata"):
        with wiersz_starej(c, "wplata", w["id"]):
            zrodla = (Pochodzenie("wplata", _napis(w["id"])),)
            # ENTITY_ID musi być równy podmiotowi, a nowa baza go nie przechowuje. Pusty nie niesie informacji.
            entity = odczyt.tekst(w["entity_id"])
            if entity and entity != podmiot:
                c.odmowa(
                    "przeniesienie.obcy_podmiot",
                    zrodla,
                    "Wpłata należy do innego podmiotu niż ten przenoszony.",
                    CO_DALEJ_OBCY_PODMIOT,
                )
                continue
            stary = _napis(w["rodzaj"])
            rodzaj = _rodzaj_wplaty(stary, forma)
            if rodzaj is None:
                c.odmowa(
                    "przeniesienie.zapis_odrzucony",
                    zrodla,
                    f"Program nie zna rodzaju wpłaty „{stary}” dla tej formy firmy.",
                    "Popraw rodzaj wpłaty w starym programie albo ustaw formę firmy w konfiguracji.",
                )
                continue
            kwota_gr = odczyt.kwota_gr_lub_brak("kwota", w["kwota"])
            data = odczyt.tekst(w["data_wplaty"])
            okres = odczyt.tekst(w["okres"])
            if kwota_gr is None or data is None or okres is None:
                c.odmowa(
                    "przeniesienie.zapis_odrzucony",
                    zrodla,
                    "Wpłata nie ma kwoty, daty albo okresu.",
                    "Uzupełnij wpłatę w starym programie.",
                )
                continue
            wiersz: dict[str, SqlWartosc] = {
                "rodzaj": rodzaj,
                "data": data,
                "okres": okres,
                "kwota_gr": kwota_gr,
                "uwagi": odczyt.tekst(w["uwagi"]),
                "dokument_id": odczyt.calkowita_lub_brak("dokument_id", w["dokument_id"]),
                # Stara tabela nie ma kolumny storna, więc każda wpłata jest zapisem pierwotnym.
                "rodzaj_zapisu": "pierwotny",
            }
            utworzono = odczyt.tekst(w["utworzono"])
            if utworzono is not None:
                wiersz["utworzono"] = utworzono
            c.wstaw("wplata", wiersz, zrodla=zrodla, id=odczyt.calkowita("id", w["id"]))


def _entity_podmiotu(z: Zrodlo) -> str | None:
    wiersz = next(iter(z.wiersze("podmiot")), None)
    return None if wiersz is None else odczyt.tekst(wiersz["entity_id"])


def _rodzaj_wplaty(stary: str, forma: str | None) -> str | None:
    if stary == _SKLADKI_PLATNIKA:
        if forma == "JDG":
            return "zus_bez_podzialu"
        if forma in _FORMY_SPOLEK:
            return "zus_platnika"
        return None
    nowy = _RODZAJE_WPLAT_ZMIENIONE.get(stary, stary)
    return nowy if nowy in RODZAJE_WPLAT else None


def _zmiany_statusu(z: Zrodlo, c: Cel) -> tuple[_ZmianaStatusu, ...]:
    """Zmiany statusu VAT z `zmiana_ustawienia`, od najstarszej.

    Wartość spoza słownika daje odmowę, a zmiana bez dnia albo wartości to błąd danych.
    """
    zmiany: list[_ZmianaStatusu] = []
    for w in z.wiersze("zmiana_ustawienia"):
        with wiersz_starej(c, "zmiana_ustawienia", w["id"]):
            if _napis(w["klucz"]) != _KLUCZ_STATUS_VAT:
                continue
            dzien = odczyt.data("obowiazuje_od", w["obowiazuje_od"])
            if w["na_wartosc"] is None:
                raise odczyt.ZlaWartosc("na_wartosc", None, "status VAT")
            zrodlo = Pochodzenie("zmiana_ustawienia", _napis(w["id"]))
            status = _napis(w["na_wartosc"])
            if status not in _STATUSY_VAT:
                _odmowa_wartosci(c, (zrodlo,), "status_vat", status)
                continue
            zmiany.append(_ZmianaStatusu(zrodlo, dzien, status))
    zmiany.sort(key=lambda zmiana: zmiana.dzien)
    for poprzednia, nastepna in zip(zmiany, zmiany[1:], strict=False):
        if poprzednia.dzien == nastepna.dzien:
            c.odmowa(
                "rdzen.zmiany_w_jednym_dniu",
                (poprzednia.z, nastepna.z),
                f"Dwie zmiany statusu VAT w jednym dniu {poprzednia.dzien.isoformat()}. Nie wiadomo, który status obowiązywał.",
                "Popraw jedną z dat zmiany w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
            )
    dni = [zmiana.dzien for zmiana in zmiany]
    # Przy konflikcie dnia obie zmiany odpadają z okien, a odmowa i tak blokuje przełączenie.
    return tuple(zmiana for zmiana in zmiany if dni.count(zmiana.dzien) == 1)


def _wczesniejsza_dzialalnosc(z: Zrodlo, c: Cel, rok: int) -> None:
    """Odpowiedź o wcześniejszą działalność staje się oświadczeniem na rok rozpoczęcia.

    Profile z tą samą odpowiedzią dają jeden wiersz z wieloma źródłami. Różne odpowiedzi na jeden rok odmawiają.
    """
    odpowiedzi: dict[str, list[Pochodzenie]] = {}
    for w in z.wiersze("profil_podatkowy"):
        with wiersz_starej(c, "profil_podatkowy", w["id"]):
            flaga = _flaga("wczesniejsza_dzialalnosc", w["wczesniejsza_dzialalnosc"])
            if flaga is not None:
                odpowiedzi.setdefault(str(flaga), []).append(Pochodzenie("profil_podatkowy", _napis(w["id"])))
    if len(odpowiedzi) > 1:
        c.odmowa(
            "rdzen.wczesniejsza_sprzeczna",
            tuple(zrodlo for zrodla in odpowiedzi.values() for zrodlo in zrodla),
            "Profile podają różne odpowiedzi o wcześniejszej działalności.",
            "Popraw odpowiedź w jednym z profili w starym programie i ponów przeniesienie.",
        )
        return
    for wartosc, zrodla in odpowiedzi.items():
        c.wstaw(
            "oswiadczenie",
            {
                "rodzaj": "pit.wczesniejsza_dzialalnosc",
                "kod": "art_22k_11",
                "od": f"{rok}-01-01",
                "do": f"{rok}-12-31",
                "wartosc": wartosc,
            },
            zrodla=tuple(zrodla),
        )


def _zmiany_ustawien(z: Zrodlo, c: Cel) -> None:
    """Każda zmiana daje okno wartości od swojego dnia do dnia przed następną zmianą tego klucza.

    Okna przed pierwszą zmianą nie ma, bo stara baza nie zapisała, od kiedy obowiązywała wcześniejsza wartość.
    """
    liczba = sum(1 for _ in z.wiersze("zmiana_ustawienia"))
    if liczba:
        # Stara tabela ma historię zmian, której nowa baza nie niesie: poprzednia wartość i powiązanie z dziennikiem zostają w starym pliku.
        c.ostrzezenie(
            "przeniesienie.zmiana_ustawienia_historia",
            "zmiana_ustawienia",
            liczba,
            f"Zmiany ustawień: {liczba} wierszy zmiana_ustawienia. Poprzednia wartość, czas zapisu zmiany statusu VAT "
            "i powiązanie z wpisem dziennika zostają tylko w starym pliku ksiąg.",
        )
    zmiany: dict[str, list[tuple[date, Pochodzenie, str]]] = {}
    # Czas zastosowania zmiany idzie do `ustawienie.utworzono`, bo to moment, w którym wartość weszła. Zmiany statusu VAT nie mają go tu.
    czasy: dict[Pochodzenie, str | None] = {}
    for w in z.wiersze("zmiana_ustawienia"):
        with wiersz_starej(c, "zmiana_ustawienia", w["id"]):
            klucz = _napis(w["klucz"])
            if klucz == _KLUCZ_STATUS_VAT:
                # Status VAT ma okna w profilu VAT, zapisuje je `_profile`.
                continue
            zrodlo = Pochodzenie("zmiana_ustawienia", _napis(w["id"]))
            czasy[zrodlo] = _czas_zapisu(c, (zrodlo,), w["zastosowano_ts"])
            dzien = odczyt.data("obowiazuje_od", w["obowiazuje_od"])
            if w["na_wartosc"] is None:
                raise odczyt.ZlaWartosc("na_wartosc", None, "wartość ustawienia")
            zmiany.setdefault(klucz, []).append((dzien, zrodlo, _napis(w["na_wartosc"])))
    for klucz, lista in zmiany.items():
        lista.sort(key=lambda pozycja: pozycja[0])
        dni = [od for od, _, _ in lista]
        if len(set(dni)) < len(dni):
            for (od, zrodlo_a, _), (nastepny, zrodlo_b, _) in zip(lista, lista[1:], strict=False):
                if od == nastepny:
                    c.odmowa(
                        "rdzen.zmiany_w_jednym_dniu",
                        (zrodlo_a, zrodlo_b),
                        f"Dwie zmiany klucza {klucz} w jednym dniu {od.isoformat()}. Nie wiadomo, która wartość obowiązywała.",
                        "Popraw jedną z dat zmiany w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
                    )
            continue
        for i, (od, zrodlo, wartosc) in enumerate(lista):
            do = lista[i + 1][0] - timedelta(days=1) if i + 1 < len(lista) else None
            czas = czasy[zrodlo]
            c.wstaw(
                "ustawienie",
                {
                    "klucz": klucz,
                    "wartosc": wartosc,
                    "od": od.isoformat(),
                    "do": None if do is None else do.isoformat(),
                    **({} if czas is None else {"utworzono": czas}),
                },
                zrodla=(zrodlo,),
            )
