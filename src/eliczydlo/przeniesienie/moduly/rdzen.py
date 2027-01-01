"""Przeniesienie kursów walut, profili, ustawień, kartotek firmy i wpłat do urzędów z modułu rdzen.

Kartoteki to podmiot, forma prawna, osoby, umowy, wspólnicy, okresy zawieszenia, kontrahenci i zmiany ustawień.

Los kluczy `config.toml` jest w `los_konfiguracji.tsv`. Wpis bez daty obowiązywania nie trafia do bazy,
dopóki użytkownik nie poda dnia, bo stary program nie zapisał okna, w którym obowiązywał.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TypeVar

from eliczydlo.moduly.rdzen.dane_zapisy import RODZAJE_WPLAT
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.kwoty import na_gr
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.moduly import rdzen_dokumenty, rdzen_dziennik
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.odmowa import Odmowa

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
_KLUCZ_STATUS_VAT = "dzialalnosc.status_vat"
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
    na: str
    data_kursu: str
    kurs: str
    tabela: str | None
    data_publikacji: str | None
    zrodlo: str | None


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
    _profile(z, c)
    _podmiot(z, c)
    _forma_prawna(z, c)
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
    grupy: dict[tuple[str, str, str], list[_Kurs]] = {}
    for kurs in _kursy_ze_starych_tabel(z):
        grupy.setdefault((kurs.cel, kurs.waluta, kurs.data_kursu), []).append(kurs)
    for (_, waluta, dzien), wiersze in grupy.items():
        zrodla = tuple(w.z for w in wiersze)
        wybrany = _wybrany_kurs(c, zrodla, waluta, dzien, wiersze)
        if wybrany is None:
            continue
        pierwszy = wiersze[0]
        c.wstaw(
            "kurs_waluty",
            {
                "cel": pierwszy.cel,
                "waluta": waluta,
                "w_walucie": "PLN",
                "na": pierwszy.na,
                "data_kursu": dzien,
                "kurs": wybrany,
                "tabela": pierwszy.tabela,
                "data_publikacji": pierwszy.data_publikacji,
                "zrodlo": pierwszy.zrodlo,
            },
            zrodla=zrodla,
        )


def _wybrany_kurs(
    c: Cel,
    zrodla: tuple[Pochodzenie, ...],
    waluta: str,
    dzien: str,
    wiersze: list[_Kurs],
) -> str | None:
    wartosci: dict[Decimal, str] = {}
    for w in wiersze:
        # Liczby porównuje się jako Decimal, więc 4.25 i 4.2500 to ta sama wartość.
        wartosci.setdefault(Decimal(w.kurs), w.kurs)
    if len(wartosci) == 1:
        return next(iter(wartosci.values()))
    teksty = tuple(sorted(wartosci.values()))
    # Różne kursy tego samego dnia to pytanie do użytkownika, bo żaden z nich nie jest błędem programu.
    return c.sprawa(
        "rdzen.kurs_roznica",
        zrodla,
        f"Kursy {waluta} z dnia {dzien} różnią się: {', '.join(teksty)}.",
        teksty,
    )


def _kursy_ze_starych_tabel(z: Zrodlo) -> Iterator[_Kurs]:
    for w in z.wiersze("kurs_ebc_waluty"):
        rok, dzien = _napis(w["rok"]), _napis(w["dzien_kursu"])
        yield _Kurs(
            z=Pochodzenie("kurs_ebc_waluty", f"{rok}|{_napis(w['waluta'])}|{dzien}"),
            cel=CEL_EBC,
            waluta=_napis(w["waluta"]),
            na=rok,
            data_kursu=dzien,
            kurs=_napis(w["kurs"]),
            tabela=None,
            data_publikacji=None,
            zrodlo=_tekst(w["zrodlo"]),
        )
    for w in z.wiersze("kurs_euro_sme"):
        rok, dzien = _napis(w["rok"]), _napis(w["dzien_kursu"])
        yield _Kurs(
            z=Pochodzenie("kurs_euro_sme", f"{rok}|{dzien}"),
            cel=CEL_EURO_SME,
            waluta="EUR",
            na=rok,
            data_kursu=dzien,
            kurs=_napis(w["kurs"]),
            tabela=None,
            data_publikacji=None,
            zrodlo=_tekst(w["zrodlo"]),
        )
    for w in z.wiersze("maly_podatnik_kurs"):
        yield _Kurs(
            z=Pochodzenie("maly_podatnik_kurs", _napis(w["id"])),
            cel=CEL_MALY_PODATNIK,
            waluta="EUR",
            na=_napis(w["rok"]),
            data_kursu=_napis(w["dzien_kursu"]),
            kurs=_napis(w["kurs"]),
            tabela=_tekst(w["tabela"]),
            data_publikacji=_tekst(w["data_publikacji"]),
            zrodlo=None,
        )
    oss = [(_napis(w["dzien"]), _napis(w["kurs_pln"]), _tekst(w["zrodlo"])) for w in z.wiersze("oss_kurs_ebc")]
    dni = frozenset(date.fromisoformat(dzien) for dzien, _, _ in oss)
    for dzien, kurs_pln, zrodlo in oss:
        yield _Kurs(
            z=Pochodzenie("oss_kurs_ebc", dzien),
            cel=CEL_OSS,
            waluta="EUR",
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
        elif wpis.los == "firma":
            _firmowy(z, c, klucz, wpis, wartosc, zrodlo)
        # Klucze `komputer` zostają w pliku, a `znika` nie wchodzą do bazy.


def _firmowy(
    z: Zrodlo, c: Cel, klucz: str, wpis: _Los, wartosc: object, zrodlo: tuple[Pochodzenie, ...]
) -> None:
    if wpis.tabela not in ("profil_vat", "ustawienie"):
        raise ValueError(f"Los {klucz} wskazuje tabelę {wpis.tabela}, której moduł rdzen nie zapisuje.")
    if klucz == _KLUCZ_STATUS_VAT and _ma_profil_vat(z):
        # Status VAT z configu to źródło zapasowe: gdy stara baza ma profil VAT, jego okna już są w nowej bazie.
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


def _ma_profil_vat(z: Zrodlo) -> bool:
    return any(True for _ in z.wiersze("profil_podatkowy")) or any(True for _ in z.wiersze("profil_vat_spolki"))


def _pracodawcy(dane: Mapping[str, object], c: Cel) -> None:
    lista = dane.get(_NIP_PRACODAWCOW, [])
    brak = dane.get(_BRAK_PRACODAWCOW, False)
    if not isinstance(lista, list) or not isinstance(brak, bool):
        raise ValueError("podatki.nip_pracodawcow musi być listą, a brak_pracodawcow wartością logiczną.")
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
            "wartosc": ",".join(str(nip) for nip in lista),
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


def _profile(z: Zrodlo, c: Cel) -> None:
    podatkowe = tuple(z.wiersze("profil_podatkowy"))
    spolki = tuple(z.wiersze("profil_vat_spolki"))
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
    zmiany = _zmiany_statusu(z, c)
    # Zmiana statusu poza każdym oknem nie ma gdzie wejść, więc nie wolno jej po cichu zgubić.
    for zmiana in zmiany:
        if not any(od <= zmiana.dzien and (do is None or zmiana.dzien <= do) for od, do in okna):
            c.odmowa(
                "rdzen.status_vat_zmiana",
                (zmiana.z,),
                f"Zmiana statusu VAT od {zmiana.dzien.isoformat()} nie trafia w żadne okno profilu VAT.",
                "Popraw datę zmiany albo okno profilu w starym programie i ponów przeniesienie.",
            )
    for w in podatkowe:
        if not _profil_podatkowy(c, w, zmiany):
            return
    for w in spolki:
        _profil_vat_spolki(c, w, zmiany)


def _profil_podatkowy(c: Cel, w: _Wiersz, zmiany: tuple[_ZmianaStatusu, ...]) -> bool:
    """Przenosi jeden stary profil. Zwraca `False`, gdy to karta, bo wtedy przenoszenie się zatrzymuje."""
    z = (Pochodzenie("profil_podatkowy", _napis(w["id"])),)
    forma = _napis(w["forma_opodatkowania"])
    if forma == _FORMA_KARTA:
        _odmowa_karty(c, z)
        return False
    od, do = _od(w), _do(w)
    for pole, modul in _ODPOWIEDZI_MODULU:
        if not _pusta(w[pole]):
            _odmowa_modulu(c, z, pole, w[pole], modul)
    zaliczki = _tekst(w["zaliczki_sposob"])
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
        c.wstaw(
            "profil_pit",
            {"forma": _FORMY_PIT[forma], "zaliczki": _zaliczki_profilu(wplaty, zaliczki), "od": od, "do": do},
            zrodla=z,
        )
    for okno in _rozetnij_status(*_okno(w), _napis(w["status_vat"]), z, zmiany):
        _wstaw_vat(
            c,
            okno,
            czestotliwosc=_tekst(w["czestotliwosc_jpk"]),
            metoda=_flaga("metoda_kasowa", w["metoda_kasowa"]),
            podstawa=None,
        )
    c.wstaw(
        "profil_urzad",
        {
            "kod": _napis(w["kod_urzedu_skarbowego"]),
            "nazwa": _tekst(w["nazwa_urzedu"]),
            "adres": _tekst(w["adres_urzedu"]),
            "nip": _tekst(w["nip_urzedu"]),
            "od": od,
            "do": do,
        },
        zrodla=z,
    )
    return True


def _profil_vat_spolki(c: Cel, w: _Wiersz, zmiany: tuple[_ZmianaStatusu, ...]) -> None:
    z = (Pochodzenie("profil_vat_spolki", _napis(w["id"])),)
    for okno in _rozetnij_status(*_okno(w), _napis(w["status_vat"]), z, zmiany):
        _wstaw_vat(
            c,
            okno,
            czestotliwosc=_tekst(w["czestotliwosc_jpk"]),
            metoda=_flaga("metoda_kasowa", w["metoda_kasowa"]),
            podstawa=_tekst(w["podstawa"]),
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
            },
            zrodla=okno.zrodla,
        )


def _od(w: _Wiersz) -> str:
    return _napis(w["obowiazuje_od"])


def _do(w: _Wiersz) -> str | None:
    return _tekst(w["obowiazuje_do"]) or None


def _okno(w: _Wiersz) -> tuple[date, date | None]:
    do = _do(w)
    return date.fromisoformat(_od(w)), None if do is None else date.fromisoformat(do)


def _nakladaja_sie(okna: list[tuple[date, date | None]]) -> bool:
    for i, (od, do) in enumerate(okna):
        for od_innego, do_innego in okna[i + 1 :]:
            if od <= (do_innego or date.max) and od_innego <= (do or date.max):
                return True
    return False


def _flaga(pole: str, wartosc: int | float | str | bytes | None) -> int | None:
    if wartosc is None:
        return None
    if isinstance(wartosc, int | float) and wartosc in (0, 1):
        return int(wartosc)
    raise ValueError(f"Pole {pole} ma wartość {wartosc!r} spoza 0 i 1, a stara migracja tego nie dopuszcza.")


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


def _tekst(wartosc: object) -> str | None:
    return None if wartosc is None else _napis(wartosc)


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


def _data_konfiguracji(
    z: Zrodlo, c: Cel, klucz: str, zrodla: tuple[Pochodzenie, ...], kod: str, opis: str
) -> date | None:
    # Brak daty w configu to pytanie do użytkownika, bo program nie zgaduje dnia początku.
    tekst = _tekst_konfiguracji(z, klucz)
    if tekst is None:
        return c.data(kod, zrodla, opis)
    return date.fromisoformat(tekst)


def _calkowita(wartosc: object) -> int | None:
    if wartosc is None:
        return None
    if isinstance(wartosc, bool) or not isinstance(wartosc, int):
        raise ValueError(f"Oczekiwano liczby całkowitej, a jest {wartosc!r}.")
    return wartosc


def _jedna(klucz: str, pole: str, wartosci: Iterable[_T | None]) -> _T | None:
    # Jeden kontrahent ma jedną wartość pola. Różne wartości znaczyłyby sprzeczne stare dane.
    rozne = {wartosc for wartosc in wartosci if wartosc is not None}
    if len(rozne) > 1:
        raise ValueError(f"Kontrahent {klucz} ma różne wartości pola {pole} w starych tabelach.")
    return next(iter(rozne), None)


def _czas_zapisu(c: Cel, zrodla: tuple[Pochodzenie, ...], wartosc: object) -> str | None:
    """Czas zapisu bez przeliczenia, bo stara baza zapisuje go już w UTC. Inny kształt to odmowa, nie zgadywanie."""
    tekst = _tekst(wartosc)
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
    nip = _tekst_konfiguracji(z, "firma.nip")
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
    utworzono = _czas_zapisu(c, zrodla, w["utworzono_ts"])
    if utworzono is None:
        return
    # Nazwa z dawnego podmiotu nie ma kolumny w podmiot; firma.nazwa idzie do ustawienia.
    c.wstaw(
        "podmiot",
        {
            "nip": nip,
            "regon": _tekst_konfiguracji(z, "firma.regon"),
            "krs": _tekst_konfiguracji(z, "spolka.krs"),
            "data_rozpoczecia": dzien.isoformat(),
            "data_zakonczenia": _tekst_konfiguracji(z, "dzialalnosc.data_zakonczenia"),
            "utworzono": utworzono,
        },
        zrodla=zrodla,
        id=_calkowita(w["id"]),
    )
    # Odpowiedź o wcześniejszej działalności dotyczy roku rozpoczęcia, więc bierze go z tej samej daty firmy.
    _wczesniejsza_dzialalnosc(z, c, dzien.year)


_FORMY_KSIEG = ("KPIR", "EWIDENCJA_RYCZALTU", "KSIEGI_RACHUNKOWE")
# Forma z configu (jak w `FORMY_PRAWNE`) na kod tabeli `forma_prawna`. Inna wartość to odmowa, nie błąd CHECK.
_FORMY_PRAWNE: dict[str, str] = {"jdg": "JDG", "sp_cywilna": "SPOLKA_CYWILNA", "sp_zoo": "SPOLKA_ZOO"}


def _forma_prawna(z: Zrodlo, c: Cel) -> None:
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
    forma = _FORMY_PRAWNE.get(forma_konfiguracji)
    if forma is None:
        c.odmowa(
            "rdzen.forma_prawna_nieznana",
            konfiguracja,
            f"Forma {forma_konfiguracji!r} nie jest jedną z form programu.",
            "Popraw firma.forma_prawna w config.toml.",
        )
        return
    wiersze = list(z.wiersze("przeksztalcenie"))
    if len(wiersze) > 1:
        raise ValueError("Stara tabela przeksztalcenie ma więcej niż jeden wiersz.")
    od: date | None
    zrodla: tuple[Pochodzenie, ...]
    id_nowe: int | None
    if wiersze:
        # Dzień wpisu do KRS zaczyna nowe okno formy, a stara baza nie ma innej daty.
        w = wiersze[0]
        zrodla = (Pochodzenie("przeksztalcenie", _napis(w["id"])),)
        tekst_od = _tekst(w["data_wpisu_krs"])
        if tekst_od is None:
            raise ValueError("Przeksztalcenie bez daty wpisu do KRS.")
        od = date.fromisoformat(tekst_od)
        id_nowe = _calkowita(w["id"])
    else:
        zrodla = konfiguracja
        od = c.data("rdzen.forma_prawna_od", zrodla, "Od kiedy obowiązuje forma prawna firmy?")
        id_nowe = None
    if od is None:
        return
    # Księgę wybiera użytkownik, bo stara baza nie zapisała, którą prowadziła firma.
    ksiega = c.sprawa("rdzen.forma_prawna_ksiega", zrodla, "Która księga prowadzi firmę?", _FORMY_KSIEG)
    if ksiega is None:
        return
    c.wstaw(
        "forma_prawna",
        {"forma": forma, "ksiega": ksiega, "od": od.isoformat()},
        zrodla=zrodla,
        id=id_nowe,
    )


def _osoby(z: Zrodlo, c: Cel) -> None:
    for w in z.wiersze("ubezpieczony"):
        zrodla = (Pochodzenie("ubezpieczony", _napis(w["id"])),)
        aktywny = _calkowita(w["aktywny"])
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
            raise ValueError(f"Pole aktywny w ubezpieczony ma wartość {aktywny!r}.")
        wiersz: dict[str, SqlWartosc] = {pole: _tekst(w[pole]) for pole in _OSOBA_TAKIE_SAME}
        # Stare `prawo_emerytury_renty` i `stopien_niepelnosprawnosci` nie mają kolumny w osoba, więc nie wchodzą do bazy.
        wiersz["wycofano"] = wycofano
        c.wstaw("osoba", wiersz, zrodla=zrodla, id=_calkowita(w["id"]))


def _umowy(z: Zrodlo, c: Cel) -> None:
    for w in z.wiersze("umowa"):
        # `dokument_id` zostaje pusty, bo dokumenty przenosi osobny moduł (los KLUCZ_NIEGOTOWY).
        c.wstaw(
            "umowa",
            {
                "rodzaj": _tekst(w["rodzaj"]),
                "nazwa": _tekst(w["nazwa"]),
                "kontrahent": _tekst(w["kontrahent"]),
                "numer": _tekst(w["numer"]),
                "data_wygasniecia": _tekst(w["data_wygasniecia"]),
                "bezterminowa": _calkowita(w["bezterminowa"]),
                "zamknieta_dnia": _tekst(w["zamknieta_dnia"]),
                "uwagi": _tekst(w["uwagi"]),
            },
            zrodla=(Pochodzenie("umowa", _napis(w["id"])),),
            id=_calkowita(w["id"]),
        )


def _wspolnicy(z: Zrodlo, c: Cel) -> None:
    for w in z.wiersze("wspolnik_spolki"):
        zrodla = (Pochodzenie("wspolnik_spolki", _napis(w["id"])),)
        forma = _FORMY_PIT.get(_napis(w["forma_opodatkowania"]))
        if forma is None:
            _odmowa_wartosci(c, zrodla, "forma_opodatkowania", w["forma_opodatkowania"])
            continue
        utworzono = _czas_zapisu(c, zrodla, w["wpisano_ts"])
        if utworzono is None:
            continue
        c.wstaw(
            "wspolnik",
            {
                "nazwa": _tekst(w["nazwa"]),
                "udzial_licznik": _calkowita(w["udzial_licznik"]),
                "udzial_mianownik": _calkowita(w["udzial_mianownik"]),
                "forma": forma,
                "od": _tekst(w["obowiazuje_od"]),
                "do": _tekst(w["obowiazuje_do"]),
                "utworzono": utworzono,
            },
            zrodla=zrodla,
            id=_calkowita(w["id"]),
        )


def _okresy_zawieszenia(z: Zrodlo, c: Cel) -> None:
    for w in z.wiersze("okres_zawieszenia"):
        # `przychody_kasowe` nie ma kolumny w okres_zawieszenia, więc nie wchodzi do bazy.
        c.wstaw(
            "okres_zawieszenia",
            {
                "rejestr": _tekst(w["rejestr"]),
                "podstawa": _tekst(w["podstawa"]),
                "od": _tekst(w["od"]),
                "do": _tekst(w["do"]),
            },
            zrodla=(Pochodzenie("okres_zawieszenia", _napis(w["id"])),),
            id=_calkowita(w["id"]),
        )


@dataclass(frozen=True, slots=True)
class _KontrahentStary:
    z: Pochodzenie
    nip: str | None
    nazwa: str | None
    adres: str | None
    powiazany: int | None


def _kontrahenci(z: Zrodlo, c: Cel) -> None:
    """Jeden kontrahent na identyfikator. Wiersze z kontrahenci_cache i kontrahent_powiazany zlewają się w jeden."""
    grupy: dict[str, list[_KontrahentStary]] = {}
    for w in z.wiersze("kontrahenci_cache"):
        nip = _tekst(w["nip"])
        if nip is None or not _NIP.fullmatch(nip):
            raise ValueError(f"NIP w kontrahenci_cache ma zły kształt: {nip!r}.")
        grupy.setdefault(f"PL{nip}", []).append(
            _KontrahentStary(
                z=Pochodzenie("kontrahenci_cache", nip),
                nip=nip,
                nazwa=_tekst(w["nazwa"]),
                adres=_tekst(w["adres"]),
                powiazany=None,
            )
        )
    for w in z.wiersze("kontrahent_powiazany"):
        identyfikator = _napis(w["identyfikator"])
        nip_powiazany, klucz = _klucz_kontrahenta(identyfikator)
        grupy.setdefault(klucz, []).append(
            _KontrahentStary(
                z=Pochodzenie("kontrahent_powiazany", identyfikator),
                nip=nip_powiazany,
                nazwa=None,
                adres=None,
                powiazany=_calkowita(w["podmiot_powiazany"]),
            )
        )
    for klucz, grupa in grupy.items():
        c.wstaw(
            "kontrahent",
            {
                "nip": _jedna(klucz, "nip", [s.nip for s in grupa]),
                "identyfikator": klucz,
                "nazwa": _jedna(klucz, "nazwa", [s.nazwa for s in grupa]),
                "adres": _jedna(klucz, "adres", [s.adres for s in grupa]),
                "powiazany": _jedna(klucz, "powiazany", [s.powiazany for s in grupa]),
            },
            zrodla=tuple(s.z for s in grupa),
        )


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
        zrodla = (Pochodzenie("wplata", _napis(w["id"])),)
        # ENTITY_ID musi być równy podmiotowi, a nowa baza go nie przechowuje. Pusty nie niesie informacji.
        entity = _tekst(w["entity_id"])
        if entity and entity != podmiot:
            c.odmowa(
                "przeniesienie.obcy_podmiot",
                zrodla,
                "Wpłata należy do innego podmiotu niż ten przenoszony.",
                "Usuń wpłatę obcego podmiotu ze starej bazy przed przeniesieniem.",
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
        try:
            kwota_gr = na_gr(_tekst(w["kwota"]))
        except Odmowa as odmowa:
            c.odmowa(odmowa.kod, zrodla, odmowa.komunikat, odmowa.co_dalej)
            continue
        data = _tekst(w["data_wplaty"])
        okres = _tekst(w["okres"])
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
            "uwagi": _tekst(w["uwagi"]),
            # Stara tabela nie ma kolumny storna, więc każda wpłata jest zapisem pierwotnym.
            "rodzaj_zapisu": "pierwotny",
        }
        utworzono = _tekst(w["utworzono"])
        if utworzono is not None:
            wiersz["utworzono"] = utworzono
        c.wstaw("wplata", wiersz, zrodla=zrodla, id=_calkowita(w["id"]))


def _entity_podmiotu(z: Zrodlo) -> str | None:
    wiersz = next(iter(z.wiersze("podmiot")), None)
    return None if wiersz is None else _tekst(wiersz["entity_id"])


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
        if _napis(w["klucz"]) != _KLUCZ_STATUS_VAT:
            continue
        if w["obowiazuje_od"] is None or w["na_wartosc"] is None:
            raise ValueError(f"Zmiana {_napis(w['id'])} nie ma dnia albo wartości.")
        zrodlo = Pochodzenie("zmiana_ustawienia", _napis(w["id"]))
        status = _napis(w["na_wartosc"])
        if status not in _STATUSY_VAT:
            _odmowa_wartosci(c, (zrodlo,), "status_vat", status)
            continue
        zmiany.append(_ZmianaStatusu(zrodlo, date.fromisoformat(_napis(w["obowiazuje_od"])), status))
    zmiany.sort(key=lambda zmiana: zmiana.dzien)
    for poprzednia, nastepna in zip(zmiany, zmiany[1:], strict=False):
        if poprzednia.dzien == nastepna.dzien:
            raise ValueError(f"Dwie zmiany statusu VAT w jednym dniu {poprzednia.dzien.isoformat()}.")
    return tuple(zmiany)


def _wczesniejsza_dzialalnosc(z: Zrodlo, c: Cel, rok: int) -> None:
    """Odpowiedź o wcześniejszą działalność staje się oświadczeniem na rok rozpoczęcia.

    Profile z tą samą odpowiedzią dają jeden wiersz z wieloma źródłami. Różne odpowiedzi na jeden rok odmawiają.
    """
    odpowiedzi: dict[str, list[Pochodzenie]] = {}
    for w in z.wiersze("profil_podatkowy"):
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
    zmiany: dict[str, list[tuple[date, Pochodzenie, str]]] = {}
    for w in z.wiersze("zmiana_ustawienia"):
        klucz = _napis(w["klucz"])
        if klucz == _KLUCZ_STATUS_VAT:
            # Status VAT ma okna w profilu VAT, zapisuje je `_profile`.
            continue
        zrodlo = Pochodzenie("zmiana_ustawienia", _napis(w["id"]))
        if w["obowiazuje_od"] is None or w["na_wartosc"] is None:
            raise ValueError(f"Zmiana {_napis(w['id'])} nie ma dnia albo wartości.")
        dzien = date.fromisoformat(_napis(w["obowiazuje_od"]))
        zmiany.setdefault(klucz, []).append((dzien, zrodlo, _napis(w["na_wartosc"])))
    for klucz, lista in zmiany.items():
        lista.sort(key=lambda pozycja: pozycja[0])
        for (od, _, _), (nastepny, _, _) in zip(lista, lista[1:], strict=False):
            if od == nastepny:
                raise ValueError(f"Dwie zmiany klucza {klucz} w jednym dniu {od.isoformat()}.")
        for i, (od, zrodlo, wartosc) in enumerate(lista):
            do = lista[i + 1][0] - timedelta(days=1) if i + 1 < len(lista) else None
            c.wstaw(
                "ustawienie",
                {
                    "klucz": klucz,
                    "wartosc": wartosc,
                    "od": od.isoformat(),
                    "do": None if do is None else do.isoformat(),
                },
                zrodla=(zrodlo,),
            )
