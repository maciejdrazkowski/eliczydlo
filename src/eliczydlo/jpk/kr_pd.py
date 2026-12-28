"""Generator XML JPK_KR_PD(1): księgi handlowe spółki z o.o. (`jpk kr-pd`).

Moduł składa się z trzech kroków, każdy w osobnej funkcji:

* `zbierz` czyta księgi okresu i albo zwraca `DaneKrPd`, albo odmawia
  (`KsiegiError`, `KonfiguracjaError`). Nie pisze do bazy i nie widzi
  potwierdzeń zer, bo to sprawdza usługa `uslugi.jpk_kr_pd`.
* `buduj_xml` składa drzewo lxml z `DaneKrPd`. Jest czysta: ta sama dana i
  ta sama `data_wytworzenia` dają ten sam bajt w bajt.
* `podglad` czyta gotowy plik i liczy sumy kontrolne z zapisów, a nie z
  tego, co program zamierzał zapisać.

## Założenia, które kontrola zapyta o nie pierwsze

* Okres: zamknięty, bez dekretów roboczych. Rok obrotowy trwa 12 miesięcy;
  pierwszy okres spółki rozpoczętej w drugiej połowie przyjętego roku obrotowego
  musi kończyć się z końcem roku obrotowego następnego, jeśli trwa dłużej niż 12 miesięcy (chyba że przyczyna
  zamknięcia ksiąg, czyli likwidacja albo podstawa zamknięcia, skróciła go), a pierwszy okres
  po zmianie roku obrotowego trwa najwyżej 23 miesiące (`_najdalszy_koniec_okresu`).
  Rok obrotowy i
  rok podatkowy są równe okresowi (program tak liczy wszędzie; `profil_cit`
  nie ma dat roku podatkowego).
* Bilans otwarcia okresu kolejnego nie jest wpisem: `obroty_salda` liczy BO
  jako netto ruchów sprzed `data_od`, czyli saldo zamknięcia poprzedniego
  okresu, więc plik okresu kolejnego niesie te same salda co zamknięcie.
* ZOiS: zawsze `ZOiS7` (jednostki pozostałe). Zweryfikowane w XSD: `ZOiS7`
  ma `S_12_1` typu `TMapKontaPOZ`, a to jest słownik Załącznika nr 7 do
  rozp. MF 1314/2024 „dla pozostałych jednostek”. Polityka rachunkowości
  w programie obejmuje tylko UoR (`zalacznik_sprawozdania` 1/4/5), więc MSSF
  (`ZOiS8`, typ `TZnakowyJPK`) nie jest reprezentowalne. Nieobsługiwany jest
  wariant `ZOiS3` (Załącznik nr 3, jednostki z art. 3 ust. 2 ustawy o pożytku
  publicznym), czyli spółka non-profit: program nie ma danych, żeby go wykryć.
  Estoński CIT: program nie ma flagi, ten przypadek nie jest rozpoznawany.
* S_3 (konto nadrzędne) to `konto.numer_nadrzedny`. Konto bez nadrzędnego
  dostaje własny numer. Konwencja MF dla takiego konta nie jest w
  schemacie ani w opisie elementów, więc wymaga potwierdzenia w FAQ MF
  przed pierwszym użyciem produkcyjnym (`_numer_nadrzedny_do_zois`).
* S_12_1 (znacznik konta): `konto.znacznik_jpk_kr`, a konto analityczne
  bez znacznika dziedziczy znacznik konta nadrzędnego. Odmowa wymienia
  wszystkie konta bez znacznika naraz.
* Dziennik: zapisy zatwierdzonych i stornowanych dekretów rodzaju zwykłego
  z datą w okresie. Ten sam zbiór co `ksiegi.obroty_salda.zestawienie`,
  więc Z_4 sumuje się do S_6, a Z_7 do S_7. Dekret otwarcia (rodzaj
  `bilans_otwarcia`) jest w bilansie otwarcia, nie w dzienniku.
* D_1 to kolejny numer od 1 po wybranych dekretach (kolejność numeru z bazy).
  Daty zaksięgowania muszą rosnąć wraz z numerem, inaczej odmowa. Numer dekretu
  z bazy idzie do D_10 jako „nr <numer>: <opis>”.
* D_2 to stała „Dziennik”. D_9 to osoba odpowiedzialna za zapis z dekretu (`dekret.osoba_odpowiedzialna`,
  ustalona na dzień zaksięgowania). Dekret bez niej (sprzed migracji 0182) bierze `[firma] osoba_odpowiedzialna`
  z config.toml, a bez configu odmowa; config czytany jest tylko wtedy, gdy taki dekret jest w okresie.
* D_3 i Kontrahent (T_1..T_3) z dokumentu źródłowego: polski NIP (T_2 = PL) albo kod kraju
  i numer zagraniczny z faktury sprzedaży (`KontrahentKr`). Zakup nie niesie kraju, więc zostaje NIP.
* D_4, D_5, D_7 dla dekretu bez dokumentu: zapłata z wyciągu dostaje numer referencyjny banku,
  rodzaj „Wyciąg bankowy” i datę waluty pozycji; dekret z numerem dowodu wpisanym przy księgowaniu
  dostaje ten numer, rodzaj z typu dowodu i datę dowodu (albo datę operacji); pozostałe dekrety
  wewnętrzne dostają numer „DW-<numer>”, rodzaj „Dowód wewnętrzny” i datę operacji
  (`_dowod_bez_dokumentu`). Dekret z dokumentem wymaga numeru i daty dokumentu.
* D_12 (numer KSeF): wymagany dla dokumentu `zrodlo` `ksef` albo
  `wystawienie`, odmowa, gdy go brak. Pomijany dla `import`, `recznie`
  i dla faktury odrzuconej albo wystawionej w trybie `komunikat` (`_faktura_bez_numeru_ksef`).
* RPD: K_2 z przychodu niepodatkowego, K_4 z kosztu niestanowiącego
  kosztu (`nkup`; ewidencja nie rozróżnia różnic
  trwałych od czasowych, więc to ostrzeżenie), K_7 z przychodu spoza ksiąg,
  K_8 z kosztu spoza ksiąg, K_5 z amortyzacji zwiększającej dochód, K_8
  z amortyzacji zmniejszającej dochód (`_pole_korekty`). K_1, K_3, K_6
  nie mają źródła w ewidencji: zawsze zero, wymagają potwierdzenia.
* Każde zero w RPD wymaga potwierdzenia w dzienniku zdarzeń per okres i
  per pole (sprawdza usługa).
* Grupa VAT: program nie zna trybu rozliczeń VAT spółki. Stałe ostrzeżenie
  w wyniku, nie odmowa.

## Obowiązek i termin

Podstawa: art. 9 ust. 1c ustawy o CIT w brzmieniu z Dz.U. 2026 poz. 779
(art. 2 pkt 1 lit. a i art. 5 nowelizacji): do końca siódmego
miesiąca po zakończeniu roku podatkowego. Od którego roku, rozstrzyga art. 66
ust. 2 pkt 2 i 3 ustawy z 29.10.2021 (Dz.U. 2021 poz. 2105) w brzmieniu z
Dz.U. 2023 poz. 1059: spółka na JPK_V7M od okresu rozpoczynającego się po
31.12.2025, pozostałe od okresu rozpoczynającego się po 31.12.2026.
Struktura i zakres danych: rozporządzenie MF z 16.08.2024
(Dz.U. 2024 poz. 1314). Pełne źródła: `zrodla-jpk-kr-pd/ZRODLA.md`.
Obowiązek i termin liczy `uslugi.skrzynka`; ten moduł ich nie wyznacza
i nie wysyła pliku.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.jpk import do_bajtow
from eliczydlo.jpk.ewp import czas_utc
from eliczydlo.ksef.numer import WZOR_NUMERU_KSEF
from eliczydlo.ksiegi import obroty_salda
from eliczydlo.ksiegi.model import (
    MAKS_MIESIECY_PO_ZMIANIE_ROKU,
    STATUSY_W_KSIEGACH,
    OkresObrotowy,
    dodaj_miesiace,
    koniec_okresu_miesiecy,
    na_grosze,
    nr_w_dzienniku_sql,
    poczatek_przyjetego_roku,
)
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.rejestr_vat.import_uslug import BEZ_NUMERU, KRAJE_UE, klasyfikuj_dostawce

TNS = "http://jpk.mf.gov.pl/wzor/2024/09/04/09041/"
ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/"
KUS = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/KodyUrzedowSkarbowych/"

NAZWA_SCHEMATU = "Schemat_JPK_KR_PD_1_1.xsd"
ZNACZNIK_TYPU = "TMapKontaPOZ"

POLA_RPD: tuple[str, ...] = ("K_1", "K_2", "K_3", "K_4", "K_5", "K_6", "K_7", "K_8")
#: Pola RPD, których ewidencja `roznica_podatkowa` nie zasila. K_1 i K_6 mają źródło w charakterze
#: przychodu i roku ujęcia kosztu (`_pole_korekty`), K_3 nie ma żadnego.
POLA_BEZ_ZRODLA: tuple[str, ...] = ("K_3",)
#: Opisy zgodne z dokumentacją pól w `Schemat_JPK_KR_PD_1_1.xsd` (test porównuje je z plikiem).
OPIS_POL_RPD: dict[str, str] = {
    "K_1": "przychody zwolnione z opodatkowania",
    "K_2": "przychody niepodlegające opodatkowaniu w roku bieżącym",
    "K_3": "przychody podlegające opodatkowaniu w roku bieżącym, ujęte w księgach rachunkowych lat ubiegłych",
    "K_4": "koszty niestanowiące kosztów uzyskania przychodów",
    "K_5": "koszty nieuznawane za koszty uzyskania przychodów w bieżącym roku",
    "K_6": "koszty uznawane za koszty uzyskania przychodów w roku bieżącym, ujęte w księgach lat ubiegłych",
    "K_7": "przychody podlegające opodatkowaniu nie ujmowane w księgach rachunkowych",
    "K_8": "koszty uznawane za koszty uzyskania przychodów nie ujmowane w księgach rachunkowych",
}
#: Rodzaj korekty z ewidencji `roznica_podatkowa` → pole RPD. Amortyzacja
#: jest rozstrzygana po kierunku (`_pole_korekty`), nie tutaj.
POLE_RODZAJU_ROZNICY: dict[str, str] = {
    "nkup": "K_4",
    "przychod_niepodatkowy": "K_2",
    "koszt_podatkowy_spoza_ksiag": "K_8",
    "przychod_podatkowy_spoza_ksiag": "K_7",
}

OSTRZEZENIE_VAT_KWARTALNY = (
    "Program nie zna trybu rozliczeń VAT tego podmiotu. Wg harmonogramu MF "
    "spółki rozliczające VAT kwartalnie (JPK_V7K) składają JPK_KR_PD od "
    "1.01.2027; sprawdź obowiązek przed wysyłką."
)
OSTRZEZENIE_NKUP = (
    "K_4 zawiera koszty niestanowiące kosztu uzyskania przychodu bez "
    "rozróżnienia różnic trwałych i czasowych (przyjęte mapowanie: nkup "
    "→ K_4). Sprawdź klasyfikację przed wysyłką."
)
#: Koszt bez roku ujęcia idzie do K_8, choć koszt ujęty w księgach lat ubiegłych należy do K_6.
OSTRZEZENIE_KOSZT_SPOZA_KSIEG = (
    "K_8 zawiera koszty nieujęte w księgach tego okresu. Koszt ujęty w księgach lat ubiegłych należy "
    "do K_6 i trafia tam tylko z podanym rokiem ujęcia. Sprawdź wiersze bez roku przed wysyłką."
)
OSTRZEZENIE_AMORTYZACJA = (
    "K_5 i K_8 zawierają różnice amortyzacji bilansowej i podatkowej z "
    "kartoteki środków trwałych. Mapowanie zwiększającej na K_5 i "
    "zmniejszającej na K_8 jest przyjęte w programie."
)

_MAX_OPIS_DEKRETU = 512
#: D_9 to TZnakowyJPK, tak jak `[firma] osoba_odpowiedzialna` w `core.config` (tam ten sam limit).
_MAKS_OSOBA_D_9 = 256
#: TNrIdentyfikacjiPodatkowej z `ElementarneTypyDanych_v10-0E.xsd`: 1-50 znaków.
_MAKS_NR_KONTRAHENTA = 50
_MAX_OPIS_ZAPISU = 512
_STATUSY_SQL = ", ".join("?" for _ in STATUSY_W_KSIEGACH)
#: Warunek na dekrety dziennika okresu (parametry: okres, statusy, data od, data do). ZOiS i dziennik
#: czytają go razem, więc konto wchodzi do ZOiS dokładnie wtedy, gdy są na nim zapisy w dzienniku.
_WARUNEK_DZIENNIKA_SQL = (
    f"d.okres_id = ? AND d.status IN ({_STATUSY_SQL}) AND d.rodzaj <> 'bilans_otwarcia' "
    "AND d.data_operacji >= ? AND d.data_operacji <= ?"
)
_RODZAJ_DOWODU: dict[str, str] = {
    "faktura_sprzedazy": "Faktura",
    "faktura_zakupu": "Faktura",
    "wyciag_bankowy": "Wyciąg bankowy",
    "upo": "Potwierdzenie UPO",
    "inny": "Inny dokument",
}
#: Zaślepka SWIFT w polu referencji MT940, gdy bank nie podał referencji. Parser zostawia ją w danych,
#: bo wchodzi do klucza idempotencji pozycji, a tutaj się ją rozpoznaje jako brak numeru dowodu.
_ZASLEPKA_BRAKU_REFERENCJI = "NONREF"
#: D_5 dekretu z numerem dowodu wpisanym przy księgowaniu: nazwa wynika z `TypDowodu` (migracja 0183).
_NAZWA_TYPU_DOWODU: dict[str, str] = {
    "zewnetrzny_obcy": "Dowód zewnętrzny obcy",
    "zewnetrzny_wlasny": "Dowód zewnętrzny własny",
    "wewnetrzny": "Dowód wewnętrzny",
    "zbiorczy": "Dowód zbiorczy",
    "zastepczy": "Dowód zastępczy",
    "rozliczeniowy": "Dowód rozliczeniowy",
    "korygujacy": "Dowód korygujący",
}
#: Polski NIP wg `TNrNIP` z XSD. Prostsze `[0-9]{10}` przepuściłoby NIP z zerem
#: na początku, którego schemat nie przyjmuje.
_WZOR_NIP_PL = re.compile(r"[1-9]((\d[1-9])|([1-9]\d))\d{7}")


@dataclass(frozen=True)
class Siedziba:
    """Adres siedziby z kluczy `[firma] siedziba_*` (AdresPol)."""

    wojewodztwo: str
    powiat: str
    gmina: str
    miejscowosc: str
    kod_pocztowy: str
    nr_domu: str
    ulica: str | None
    nr_lokalu: str | None


@dataclass(frozen=True)
class Podmiot:
    nip: str
    nazwa: str
    regon: str | None
    siedziba: Siedziba


@dataclass(frozen=True)
class ZapisKr:
    """KontoZapis: jedna pozycja dekretu po jednej stronie jednego konta."""

    lp: int
    opis: str
    konto: str
    strona: str
    kwota_grosze: int


@dataclass(frozen=True)
class KontrahentKr:
    """Kontrahent: T_2 to kraj nadania identyfikatora, T_3 to numer bez kodu kraju.
    Kod T_1 i D_3 to sam NIP dla Polski, a przy zagranicznym numerze kod kraju i numer."""

    kod_kraju: str
    numer: str

    @property
    def kod(self) -> str:
        return self.numer if self.kod_kraju == "PL" else f"{self.kod_kraju}{self.numer}"


@dataclass(frozen=True)
class DekretKr:
    """Dziennik: jeden zatwierdzony (lub stornowany) dekret okresu."""

    numer: int
    #: D_1: ciągły numer w dzienniku okresu (ten sam, co w dzienniku i eksporcie księgi).
    nr_w_dzienniku: int
    kontrahent: KontrahentKr | None
    d_4: str
    d_5: str
    d_6: date
    d_7: date
    d_8: date
    #: D_9: osoba odpowiedzialna za zapis, z dekretu albo (dla dekretu bez niej) z configu.
    d_9: str
    d_10: str
    d_11_grosze: int
    d_12_ksef: str | None
    zapisy: tuple[ZapisKr, ...]


@dataclass(frozen=True)
class WierszZoisKr:
    """ZOiS7: saldo i obroty jednego konta ostatecznego zapisu."""

    konto: str
    nazwa: str
    nadrzedne: str
    znacznik: str
    bo_wn_grosze: int
    bo_ma_grosze: int
    obroty_wn_grosze: int
    obroty_ma_grosze: int
    saldo_wn_grosze: int
    saldo_ma_grosze: int


@dataclass(frozen=True)
class DaneKrPd:
    okres_id: int
    okres_od: date
    okres_do: date
    podmiot: Podmiot
    kontrahenci: tuple[KontrahentKr, ...]
    zois: tuple[WierszZoisKr, ...]
    dzienniki: tuple[DekretKr, ...]
    rpd_grosze: dict[str, int]
    #: Pola RPD równe zero: wymagają potwierdzenia w dzienniku zdarzeń.
    zera: tuple[str, ...]
    ostrzezenia: tuple[str, ...]
    #: Spółka na ryczałcie od dochodów spółek: `Znacznik_EST` w danych podmiotu (XSD JPK_KR_PD).
    znacznik_est: bool = False


@dataclass(frozen=True)
class PodgladKrPd:
    """Stan pliku JPK_KR_PD odczytany z samego pliku (nie z bazy)."""

    okres_od: str
    okres_do: str
    kod_urzedu: str
    liczba_dekretow: int
    liczba_zapisow: int
    suma_d_11: Decimal
    suma_z_4: Decimal
    suma_z_7: Decimal
    c_1: int
    c_2: Decimal
    c_3: int
    c_4: Decimal
    c_5: Decimal
    rpd: dict[str, Decimal]
    niezgodnosci: tuple[str, ...]


def _grosze_na_tekst(grosze: int) -> str:
    return f"{Decimal(grosze) / 100:.2f}"


def _najdalszy_koniec_okresu(
    od: date, pierwszy: bool, po_zmianie: bool = False, poczatek_roku: date | None = None
) -> date:
    """Najpóźniejszy dopuszczalny ostatni dzień okresu zaczynającego się `od`.

    Rok obrotowy trwa 12 miesięcy. Pierwszy okres spółki rozpoczętej w drugiej
    połowie przyjętego roku obrotowego wolno połączyć z rokiem następnym (art. 3
    ust. 1 pkt 9 ustawy o rachunkowości), więc kończy się z końcem przyjętego roku następnego: to
    najpóźniejszy dopuszczalny koniec, a dłuższy okres musi kończyć się dokładnie tam (`_sprawdz_okres`).
    Pierwszy okres po zmianie roku obrotowego trwa
    najwyżej 23 miesiące (art. 8 ust. 3 CIT); to, że trwa dłużej niż 12, pilnuje
    `ksiegi.model.otworz_okres`, bo tu nie ma daty poprzedniego roku."""
    if po_zmianie:
        return koniec_okresu_miesiecy(od, MAKS_MIESIECY_PO_ZMIANIE_ROKU)
    if pierwszy:
        poczatek = poczatek_przyjetego_roku(od, poczatek_roku)
        if od >= dodaj_miesiace(poczatek, 6):
            return koniec_okresu_miesiecy(poczatek, 24)
    return koniec_okresu_miesiecy(od, 12)


def _enum_znacznikow(sciezka_xsd: Path) -> frozenset[str]:
    """Wartości `TMapKontaPOZ` z pliku schematu. Czytane z XSD, nie z kopii
    w kodzie, więc zmiana słownika MF nie wymaga zmiany programu."""
    drzewo = etree.parse(str(sciezka_xsd))
    wartosci = drzewo.xpath(
        "//xsd:simpleType[@name=$nazwa]/xsd:restriction/xsd:enumeration/@value",
        namespaces={"xsd": "http://www.w3.org/2001/XMLSchema"},
        nazwa=ZNACZNIK_TYPU,
    )
    if not wartosci:
        raise NieprawidloweDaneError(
            f"W schemacie {sciezka_xsd.name} nie ma słownika {ZNACZNIK_TYPU}.",
            kod="jpk.kr_pd_brak_slownika",
        )
    return frozenset(str(w) for w in wartosci)


def _numer_nadrzedny_do_zois(numer: str, nadrzedne: str | None) -> str:
    """S_3: konto nadrzędne, a dla konta bez nadrzędnego jego własny numer.

    Konwencja do potwierdzenia w FAQ MF przed pierwszym użyciem
    produkcyjnym. Schemat wymaga tylko niepustego identyfikatora."""
    return nadrzedne if nadrzedne else numer


def _pole_korekty(
    rodzaj: str,
    kierunek: str,
    charakter: str | None = None,
    rok_ujecia_w_ksiegach: int | None = None,
) -> str:
    if rodzaj == podatki_cit.RODZAJ_AMORTYZACJA:
        return "K_5" if kierunek == "zwieksza" else "K_8"
    if rodzaj == "przychod_niepodatkowy" and charakter == "trwaly":
        return "K_1"
    if rodzaj == "koszt_podatkowy_spoza_ksiag" and rok_ujecia_w_ksiegach is not None:
        return "K_6"
    return POLE_RODZAJU_ROZNICY[rodzaj]


def _odmow(komunikat: str, kod: str) -> KsiegiError:
    return KsiegiError(komunikat, kod=f"ksiegi.jpk_kr_pd_{kod}")


def _sprawdz_okres(conn: sqlite3.Connection, okres: OkresObrotowy) -> None:
    if okres.status != "zamkniety":
        raise _odmow(
            f"Okres „{okres.nazwa}” nie jest zamknięty. JPK_KR_PD generuje się "
            "wyłącznie z zamkniętego okresu, bo tylko wtedy dekrety i salda są "
            "ostateczne. Zamknij okres i spróbuj ponownie.",
            "okres_otwarty",
        )
    wczesniejszy = conn.execute(
        "SELECT 1 FROM okres_obrotowy WHERE data_od < ? LIMIT 1",
        (okres.data_od.isoformat(),),
    ).fetchone()
    najdluzej = _najdalszy_koniec_okresu(
        okres.data_od,
        pierwszy=wczesniejszy is None,
        po_zmianie=okres.pierwszy_po_zmianie_roku,
        poczatek_roku=okres.poczatek_roku_obrotowego,
    )
    if okres.data_do > najdluzej:
        raise _odmow(
            f"Okres „{okres.nazwa}” jest dłuższy, niż wolno. Rok obrotowy trwa "
            "dwanaście miesięcy. Pierwszy okres spółki rozpoczętej w drugiej połowie "
            "przyjętego roku obrotowego może kończyć się najpóźniej z końcem roku "
            "obrotowego następnego. Pierwszy okres po zmianie roku obrotowego trwa "
            f"najwyżej {MAKS_MIESIECY_PO_ZMIANIE_ROKU} miesięcy.",
            "okres_dluzszy_niz_rok",
        )
    # Okres dłuższy niż 12 miesięcy (tylko pierwszy od drugiej połowy roku) musi kończyć się dokładnie z końcem
    # roku następnego. Krótszy koniec, ale też dłuższy niż rok, nie łączy się z rokiem następnym, więc odmawia.
    # Okres skrócony przyczyną zamknięcia ksiąg (otwarcie likwidacji albo podstawa z `PODSTAWY_ZAMKNIECIA`)
    # kończy się w połowie miesiąca, a nie z końcem roku, więc równości nie wymaga. Górna granica `najdluzej`
    # obowiązuje dalej.
    skrocony_zamknieciem_ksiag = okres.podstawa_zamkniecia is not None or conn.execute(
        "SELECT 1 FROM likwidacja WHERE okres_przed_id = ? LIMIT 1", (okres.id,)
    ).fetchone() is not None
    dlugi = (
        not okres.pierwszy_po_zmianie_roku
        and not skrocony_zamknieciem_ksiag
        and okres.data_do > koniec_okresu_miesiecy(okres.data_od, 12)
    )
    if dlugi and okres.data_do != najdluzej:
        raise _odmow(
            f"Okres „{okres.nazwa}” trwa ponad dwanaście miesięcy, więc musi kończyć się {najdluzej.isoformat()}, "
            "z końcem roku obrotowego następnego: pierwszy okres spółki rozpoczętej w drugiej połowie roku "
            "obrotowego łączy się z rokiem następnym.",
            "okres_dluzszy_niz_rok",
        )
    robocze = conn.execute(
        "SELECT COUNT(*) FROM dekret WHERE okres_id = ? AND status = 'roboczy'",
        (okres.id,),
    ).fetchone()[0]
    if robocze:
        raise _odmow(
            f"W okresie „{okres.nazwa}” jest {robocze} dekretów roboczych. "
            "Plik nie może zawierać niezatwierdzonych zapisów: zatwierdź je "
            "albo usuń przed generowaniem.",
            "dekrety_robocze",
        )


def _konta(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return {
        str(w["numer"]): w
        for w in conn.execute(
            "SELECT numer, nazwa, numer_nadrzedny, znacznik_jpk_kr FROM konto"
        ).fetchall()
    }


def _ma_ruch(wiersz: obroty_salda.WierszZestawienia) -> bool:
    """Konto z BO, obrotem albo saldem w okresie. Zestawienie wymienia też konta z historii,
    na których nic nie zostało w okresie (dawny zapis na syntetyce po wyzerowaniu salda)."""
    return any((wiersz.bo_wn, wiersz.bo_ma, wiersz.obroty_wn, wiersz.obroty_ma, wiersz.saldo_wn, wiersz.saldo_ma))


def _konta_z_zapisami(conn: sqlite3.Connection, okres: OkresObrotowy) -> frozenset[str]:
    """Konta z zapisami w dzienniku okresu, tym samym warunkiem co `_dzienniki`."""
    wiersze = conn.execute(
        "SELECT DISTINCT z.konto_numer FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
        f"WHERE {_WARUNEK_DZIENNIKA_SQL}",
        (okres.id, *STATUSY_W_KSIEGACH, okres.data_od.isoformat(), okres.data_do.isoformat()),
    ).fetchall()
    return frozenset(str(w[0]) for w in wiersze)


def _zois(
    conn: sqlite3.Connection, okres: OkresObrotowy, konta: dict[str, sqlite3.Row], dozwolone: frozenset[str]
) -> tuple[WierszZoisKr, ...]:
    zestawienie = obroty_salda.zestawienie(conn, okres=okres, syntetycznie=False)
    zestawienie.sprawdz()
    # Konto bez ruchu w okresie nie dostaje wiersza ZOiS i nie jest kontem mieszanym, więc nie
    # może blokować generatora ani wymagać znacznika. Inaczej dawny zapis na syntetyce
    # blokowałby każdy późniejszy rok.
    # Storno czerwone zeruje obroty konta (X + (-X) = 0), więc samo saldo go nie pokazuje, a Z_3 zapisu
    # musi wskazywać konto z S_1. Dlatego konto z zapisem w dzienniku okresu wchodzi do ZOiS mimo zer.
    zapisane = _konta_z_zapisami(conn, okres)
    aktywne = [w for w in zestawienie.wiersze if _ma_ruch(w) or w.konto_numer in zapisane]
    numery = {w.konto_numer for w in aktywne}

    # Konto syntetyczne, które ma własny ruch i jednocześnie analitykę z ruchem, nie jest ani kontem
    # ostatecznym, ani czystym nadrzędnym. ZOiS nie rozstrzyga tego sam, więc program odmawia zamiast zgadywać.
    # Konto z samymi zapisami, których kwoty zeszły do zera (storno), nie ma salda do przeniesienia, więc
    # wchodzi do ZOiS bez tej odmowy.
    ruch = {w.konto_numer for w in zestawienie.wiersze if _ma_ruch(w)}
    rodzice = {str(konta[n]["numer_nadrzedny"]) for n in ruch if n in konta and konta[n]["numer_nadrzedny"]}
    mieszane = sorted(ruch & rodzice)
    if mieszane:
        raise _odmow(
            "Konta syntetyczne mają jednocześnie własne zapisy i zapisy na "
            f"analityce: {', '.join(mieszane)}. Przenieś zapisy na analitykę "
            "albo na konto syntetyczne, zanim wygeneruje się ZOiS.",
            "konto_syntetyczne_z_zapisami",
        )

    def znacznik(numer: str) -> str | None:
        wiersz = konta[numer]
        if wiersz["znacznik_jpk_kr"]:
            return str(wiersz["znacznik_jpk_kr"])
        nadrzedne = wiersz["numer_nadrzedny"]
        if nadrzedne and nadrzedne in konta and konta[nadrzedne]["znacznik_jpk_kr"]:
            return str(konta[nadrzedne]["znacznik_jpk_kr"])
        return None

    bez_znacznika = sorted(n for n in numery if znacznik(n) is None)
    if bez_znacznika:
        raise _odmow(
            "Konta bez znacznika JPK_KR (S_12_1): " + ", ".join(bez_znacznika)
            + ". Ustaw znacznik każdego konta w planie kont albo jego konta nadrzędnego.",
            "brak_znacznika",
        )
    niepoprawne = sorted(n for n in numery if znacznik(n) not in dozwolone)
    if niepoprawne:
        raise _odmow(
            "Znaczniki kont spoza słownika MF (TMapKontaPOZ): "
            + ", ".join(f"{n}={znacznik(n)}" for n in niepoprawne),
            "znacznik_spoza_slownika",
        )

    wiersze: list[WierszZoisKr] = []
    for w in aktywne:
        wiersz_konta = konta[w.konto_numer]
        nadrzedne = wiersz_konta["numer_nadrzedny"]
        wiersze.append(
            WierszZoisKr(
                konto=w.konto_numer,
                nazwa=w.konto_nazwa or w.konto_numer,
                nadrzedne=_numer_nadrzedny_do_zois(w.konto_numer, nadrzedne),
                znacznik=str(znacznik(w.konto_numer)),
                bo_wn_grosze=na_grosze(w.bo_wn),
                bo_ma_grosze=na_grosze(w.bo_ma),
                obroty_wn_grosze=na_grosze(w.obroty_wn),
                obroty_ma_grosze=na_grosze(w.obroty_ma),
                saldo_wn_grosze=na_grosze(w.saldo_wn),
                saldo_ma_grosze=na_grosze(w.saldo_ma),
            )
        )
    if not wiersze:
        raise _odmow("W okresie nie ma żadnego konta z obrotem ani saldem.", "zois_pusty")
    return tuple(wiersze)


def _dzienniki(
    conn: sqlite3.Connection, okres: OkresObrotowy, osoba_domyslna: Callable[[], str]
) -> tuple[DekretKr, ...]:
    """Dziennik okresu. Ten sam warunek na dekrety co zestawienie: status z
    `STATUSY_W_KSIEGACH`, rodzaj inny niż bilans otwarcia, data operacji w
    okresie. Dzięki temu Z_4 i Z_7 sumują się do S_6 i S_7."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        f"""
        SELECT d.id AS dekret_id, d.numer, {nr_w_dzienniku_sql('d')} AS nr_w_dzienniku,
               d.data_operacji, d.data_zaksiegowania,
               d.opis AS dekret_opis, d.osoba_odpowiedzialna, d.dokument_id, dd.typ_dowodu,
               dd.numer_dowodu, dd.data_dowodu,
               doc.rodzaj AS dok_rodzaj, doc.numer_dokumentu, doc.data_dokumentu,
               doc.nr_ksef, doc.kontrahent_nip, doc.zrodlo,
               fs.nabywca_kod_kraju AS fs_kod_kraju, fs.nabywca_rodzaj_id AS fs_rodzaj_id,
               fs.status AS fs_status, fs.offline_przypadek AS fs_offline_przypadek,
               fz.zrodlo AS fz_zrodlo, fz.kraj_dostawcy AS fz_kraj, fz.dostawca_nr_vat AS fz_nr_vat,
               z.lp, z.konto_numer, z.strona, z.kwota_grosze, z.opis AS zapis_opis,
               (SELECT MIN(rr.wyciag_pozycja_id) FROM rozliczenie_rozrachunku AS rr
                 WHERE rr.zapis_id = z.id) AS wyciag_id,
               (SELECT COUNT(DISTINCT rr.wyciag_pozycja_id) FROM rozliczenie_rozrachunku AS rr
                 WHERE rr.zapis_id = z.id) AS wyciagi_n,
               (SELECT wp.nr_referencyjny_banku FROM wyciag_pozycja AS wp
                 WHERE wp.id = (SELECT MIN(rr.wyciag_pozycja_id) FROM rozliczenie_rozrachunku AS rr
                                 WHERE rr.zapis_id = z.id)) AS wyciag_nr_ref,
               (SELECT wp.data_waluty FROM wyciag_pozycja AS wp
                 WHERE wp.id = (SELECT MIN(rr.wyciag_pozycja_id) FROM rozliczenie_rozrachunku AS rr
                                 WHERE rr.zapis_id = z.id)) AS wyciag_data
          FROM dekret AS d
          JOIN dekret_dowod AS dd ON dd.dekret_id = d.id
          JOIN zapis AS z ON z.dekret_id = d.id
          LEFT JOIN dokument AS doc ON doc.id = d.dokument_id
          LEFT JOIN faktura_sprzedazy AS fs
            ON doc.encja_typ = 'faktura_sprzedazy' AND fs.id = doc.encja_id
          LEFT JOIN faktura_zakupu AS fz
            ON doc.encja_typ = 'faktura_zakupu' AND fz.id = doc.encja_id
         WHERE {_WARUNEK_DZIENNIKA_SQL}
         ORDER BY d.numer, z.lp
        """,
        (okres.id, *STATUSY_W_KSIEGACH, okres.data_od.isoformat(), okres.data_do.isoformat()),
    ).fetchall()

    grupy: dict[int, list[sqlite3.Row]] = {}
    for w in wiersze:
        grupy.setdefault(int(w["dekret_id"]), []).append(w)

    # Dziennik idzie chronologicznie po dacie zaksięgowania (art. 14 ust. 1 UoR), a przy tej samej
    # dacie po numerze dekretu. Numer nadaje baza przy zakładaniu dekretu, więc nie rośnie razem z
    # datą: sprzedaż z datą operacji 31.12 wystawiona 05.01 ma numer niższy niż przeksięgowanie
    # zamknięcia z datą 31.12. Odmowa w takiej sytuacji blokowałaby plik za cały rok.
    def klucz_chronologii(dekret_id: int) -> tuple[str, int]:
        pierwszy = grupy[dekret_id][0]
        return (str(pierwszy["data_zaksiegowania"]), int(pierwszy["numer"]))

    dzienniki: list[DekretKr] = []
    for dekret_id in sorted(grupy, key=klucz_chronologii):
        grupa = grupy[dekret_id]
        glowny = grupa[0]
        numer = int(glowny["numer"])
        zaksiegowano = date.fromisoformat(str(glowny["data_zaksiegowania"]))
        dzienniki.append(_dekret_kr(glowny, grupa, numer, zaksiegowano, osoba_domyslna))
    if not dzienniki:
        raise _odmow("W okresie nie ma zatwierdzonych zapisów do dziennika.", "dziennik_pusty")
    return tuple(dzienniki)


def _dowod_bez_dokumentu(glowny: sqlite3.Row, grupa: list[sqlite3.Row], numer: int) -> tuple[str, str, date]:
    """D_4, D_5, D_7 dekretu bez dokumentu w kartotece.

    Zapłata z wyciągu (dekret rozlicza rozrachunek przez pozycję wyciągu) ma dowód w wyciągu: numer
    referencyjny banku, rodzaj „Wyciąg bankowy”, data waluty pozycji. Dowód wewnętrzny „DW-<numer>”
    wpisujemy tylko dla dekretu bez wyciągu i bez zewnętrznego typu dowodu (amortyzacja, zamknięcie,
    różnica kursowa). Dekret z zewnętrznym typem dowodu bez numeru odmawia, bo DW byłby wypełniaczem.
    Numer dowodu wpisany na dekrecie (w tym uzupełniony) idzie przed referencją banku.
    """
    pozycje = {int(w["wyciag_id"]) for w in grupa if w["wyciag_id"] is not None}
    if len(pozycje) > 1 or any(int(w["wyciagi_n"] or 0) > 1 for w in grupa):
        raise _odmow(
            f"Dekret nr {numer} rozlicza więcej niż jedną pozycję wyciągu, a dowód (D_4) jest jeden.",
            "wyciagow_wiele",
        )
    typ_dowodu = glowny["typ_dowodu"]
    numer_dowodu = glowny["numer_dowodu"]
    if numer_dowodu is not None:
        # Numer wpisany przy księgowaniu to dowód (D_4), więc idzie przed referencją banku: księga i wydruki
        # pokazują ten sam numer, co JPK. Typ jest źródłem w D_5: bez typu D_5 byłby wypełniaczem, więc
        # dekret odmawia zamiast przyjmować dowód wewnętrzny.
        if typ_dowodu is None:
            raise _odmow(
                f"Dekret nr {numer} ma numer dowodu „{numer_dowodu}” bez typu dowodu (D_5). Program nie zgaduje "
                "typu z numeru: uzupełnij typ poleceniem `ksiegi dekret uzupelnij-dowod`.",
                "dowod_bez_typu",
            )
        data_dowodu = glowny["data_dowodu"] or glowny["data_operacji"]
        return (
            str(numer_dowodu).strip(),
            _NAZWA_TYPU_DOWODU[typ_dowodu],
            date.fromisoformat(str(data_dowodu)),
        )
    if pozycje:
        pozycja = next(w for w in grupa if w["wyciag_id"] is not None)
        nr_referencyjny = str(pozycja["wyciag_nr_ref"] or "").strip()
        if not nr_referencyjny or nr_referencyjny.upper() == _ZASLEPKA_BRAKU_REFERENCJI:
            # Program nie zapisuje numeru wyciągu z MT940 (`:28C:` jest pomijany), więc referencji banku nie ma.
            # Dowodem jest wtedy numer wpisany na dekrecie, a nie zgadnięty identyfikator pozycji.
            raise _odmow(
                f"Dekret nr {numer} rozlicza pozycję wyciągu nr {pozycja['wyciag_id']} bez numeru "
                f"referencyjnego banku (brak albo zaślepka {_ZASLEPKA_BRAKU_REFERENCJI}), a ten numer jest "
                "dowodem (D_4). Wpisz numer dowodu dekretu: `ksiegi dekret uzupelnij-dowod --dekret "
                f"{glowny['dekret_id']} --numer-dowodu NUMER --data-dowodu RRRR-MM-DD --typ-dowodu TYP`.",
                "brak_numeru_wyciagu",
            )
        return (
            nr_referencyjny,
            "Wyciąg bankowy",
            date.fromisoformat(str(pozycja["wyciag_data"])[:10]),
        )
    if typ_dowodu is not None and typ_dowodu != "wewnetrzny":
        raise _odmow(
            f"Dekret nr {numer} ma typ dowodu „{typ_dowodu}”, ale nie ma numeru dowodu (D_4). Wpisz numer: "
            f"`ksiegi dekret uzupelnij-dowod --dekret {glowny['dekret_id']} --numer-dowodu NUMER "
            "--data-dowodu RRRR-MM-DD --typ-dowodu TYP`.",
            "dowod_bez_numeru",
        )
    return f"DW-{numer}", "Dowód wewnętrzny", date.fromisoformat(str(glowny["data_operacji"]))


def _faktura_bez_numeru_ksef(glowny: sqlite3.Row) -> bool:
    """Faktura sprzedaży, która numeru KSeF nie dostanie: odrzucona przez KSeF albo wystawiona w trybie
    „komunikat”, bez dosyłki (art. 106nf ust. 7, art. 106nha pkt 2 ustawy o VAT). D_12 dotyczy faktur
    wystawionych przy użyciu KSeF, więc dla nich pola nie ma. Faktura offline z dosyłką czeka na numer,
    więc odmowa zostaje."""
    if glowny["zrodlo"] != "wystawienie" or glowny["fs_status"] is None:
        return False
    return glowny["fs_status"] == "odrzucona" or glowny["fs_offline_przypadek"] == "komunikat"


#: Przedrostek numeru VAT UE tam, gdzie różni się od kodu kraju (Grecja: EL). Ta sama reguła co w `rejestr_vat`.
_PREFIKS_VAT_UE_INNY_NIZ_KOD = {"GR": "EL"}


def _kraj_z_przedrostka_ue(numer: str) -> tuple[str, str] | None:
    """Numer VAT UE z przedrostkiem kraju (IE6388047V, EL123456789) na kod kraju i numer bez przedrostka.

    Przedrostek musi być prawdziwym przedrostkiem VAT kraju z `KRAJE_UE` (Grecja tylko jako EL), inaczej `None`:
    numer bez przedrostka nie dostaje kraju, bo program nie zgaduje."""
    if not re.fullmatch(r"[A-Za-z]{2}[A-Za-z0-9]+", numer):
        return None
    przedrostek = numer[:2].upper()
    for kraj in KRAJE_UE:
        if przedrostek == _PREFIKS_VAT_UE_INNY_NIZ_KOD.get(kraj, kraj):
            return kraj, numer[2:].upper()
    return None


def _kontrahent_z_numerem(numer: int, kraj: str, nr_kontrahenta: str) -> KontrahentKr:
    if not 1 <= len(nr_kontrahenta) <= _MAKS_NR_KONTRAHENTA:
        raise _odmow(
            f"Dekret nr {numer} ma numer kontrahenta „{nr_kontrahenta}” pusty albo dłuższy niż "
            f"{_MAKS_NR_KONTRAHENTA} znaków (T_3).",
            "nr_kontrahenta_zly",
        )
    return KontrahentKr(kraj, nr_kontrahenta)


def _kontrahent_zakupu_poza_ksef(glowny: sqlite3.Row, numer: int) -> KontrahentKr | None:
    """Dostawca z faktury zakupu spoza KSeF: kraj i numer z wpisu faktury, przez tę samą klasyfikację co KPiR
    i import usług. Wpis BRAK to decyzja człowieka (brak numeru usługodawcy), więc dekret idzie bez kontrahenta;
    program nie wpisuje numeru za niego."""
    nr = re.sub(r"[\s.\-]", "", str(glowny["fz_nr_vat"] or "")).upper()
    if nr == BEZ_NUMERU:
        return None
    try:
        dostawca = klasyfikuj_dostawce(str(glowny["fz_kraj"] or ""), nr)
    except NieprawidloweDaneError as blad:
        raise _odmow(
            f"Dekret nr {numer} ma dostawcę spoza KSeF, którego kraj albo numer VAT nie daje się ustalić: {blad}",
            "kontrahent_zakupu_zly",
        ) from blad
    return _kontrahent_z_numerem(numer, dostawca.kraj, dostawca.nr_bez_kodu)


def _kontrahent_kr(glowny: sqlite3.Row, numer: int) -> KontrahentKr | None:
    """Kontrahent dekretu z dokumentu. Faktura sprzedaży niesie kraj i rodzaj identyfikatora nabywcy,
    więc numer zagraniczny (VAT UE albo inny identyfikator) idzie z własnym kodem kraju. Faktura zakupu spoza KSeF
    niesie kraj i numer dostawcy, więc idzie najpierw. Dokument bez faktury sprzedaży i bez takiej faktury (zakup)
    ma tylko numer: zostaje polskim NIP-em, a numer z przedrostkiem kraju UE rozbija się na kraj i numer."""
    if glowny["fz_zrodlo"] == "poza_ksef" and str(glowny["fz_kraj"] or "").upper() != "PL":
        return _kontrahent_zakupu_poza_ksef(glowny, numer)
    numer_kontrahenta = glowny["kontrahent_nip"]
    if not numer_kontrahenta:
        return None
    numer_kontrahenta = str(numer_kontrahenta)
    if glowny["fs_rodzaj_id"] in (None, "nip"):
        if _WZOR_NIP_PL.fullmatch(numer_kontrahenta):
            return KontrahentKr("PL", numer_kontrahenta)
        kraj_i_numer = _kraj_z_przedrostka_ue(numer_kontrahenta)
        if kraj_i_numer is None:
            raise _odmow(
                f"Dekret nr {numer} ma kontrahenta z NIP „{numer_kontrahenta}”, który nie jest polskim NIP "
                "(10 cyfr, wzorzec TNrNIP). Dokument bez faktury sprzedaży nie niesie kodu kraju, więc numer "
                "zagraniczny nie może tu być wpisany.",
                "nip_kontrahenta_zly",
            )
        return _kontrahent_z_numerem(numer, *kraj_i_numer)
    return _kontrahent_z_numerem(numer, str(glowny["fs_kod_kraju"]), numer_kontrahenta)


def _osoba_d_9(glowny: sqlite3.Row, numer: int, osoba_domyslna: Callable[[], str]) -> str:
    """D_9: osoba odpowiedzialna za zapis z dekretu. Dekret bez niej (NULL albo same spacje, sprzed migracji 0182)
    bierze wartość z configu; `osoba_domyslna` jest wołane tylko wtedy, więc brak configu odmawia tylko takiemu dekretowi.
    Spacje obcina się przed limitem, tak samo dla obu źródeł."""
    osoba = str(glowny["osoba_odpowiedzialna"] or "").strip()
    if not osoba:
        osoba = osoba_domyslna().strip()
    if len(osoba) > _MAKS_OSOBA_D_9:
        raise _odmow(
            f"Osoba odpowiedzialna dekretu nr {numer} ma więcej niż {_MAKS_OSOBA_D_9} znaków (D_9).",
            "osoba_za_dluga",
        )
    return osoba


def _dekret_kr(
    glowny: sqlite3.Row,
    grupa: list[sqlite3.Row],
    numer: int,
    zaksiegowano: date,
    osoba_domyslna: Callable[[], str],
) -> DekretKr:
    opis_dekretu = str(glowny["dekret_opis"] or "").strip()
    if len(opis_dekretu) > _MAX_OPIS_DEKRETU:
        raise _odmow(f"Opis dekretu nr {numer} ma więcej niż {_MAX_OPIS_DEKRETU} znaków.", "opis_za_dlugi")
    if not opis_dekretu:
        raise _odmow(f"Dekret nr {numer} nie ma opisu (D_10 jest wymagany).", "opis_pusty")
    # D_1 w pliku to kolejny numer od 1 (nadaje `zbierz`), a numer dekretu z bazy
    # idzie do opisu, bo nie ma innego pola na numer dekretu w dzienniku.
    opis_z_numerem = f"nr {numer}: {opis_dekretu}"
    if len(opis_z_numerem) > _MAX_OPIS_DEKRETU:
        raise _odmow(
            f"Opis dekretu nr {numer} z numerem dekretu ma więcej niż {_MAX_OPIS_DEKRETU} znaków.",
            "opis_za_dlugi",
        )

    if glowny["dokument_id"] is None:
        d_4, d_5, d_7 = _dowod_bez_dokumentu(glowny, grupa, numer)
        kontrahent = None
        ksef = None
    else:
        if not glowny["numer_dokumentu"]:
            raise _odmow(f"Dekret nr {numer} ma dokument bez numeru (D_4).", "brak_numeru_dokumentu")
        if not glowny["data_dokumentu"]:
            raise _odmow(f"Dekret nr {numer} ma dokument bez daty (D_7).", "brak_daty_dokumentu")
        d_4 = str(glowny["numer_dokumentu"])
        d_5 = _RODZAJ_DOWODU.get(str(glowny["dok_rodzaj"]), "Inny dokument")
        d_7 = date.fromisoformat(str(glowny["data_dokumentu"]))
        kontrahent = _kontrahent_kr(glowny, numer)
        zrodlo = str(glowny["zrodlo"])
        nr_ksef = glowny["nr_ksef"]
        if nr_ksef and not WZOR_NUMERU_KSEF.fullmatch(str(nr_ksef)):
            raise _odmow(
                f"Numer KSeF dekretu nr {numer} ({nr_ksef}) nie pasuje do wzorca TNumerKSeF.",
                "nr_ksef_zly",
            )
        if zrodlo in ("ksef", "wystawienie") and not nr_ksef and not _faktura_bez_numeru_ksef(glowny):
            raise _odmow(
                f"Dekret nr {numer} dotyczy faktury ze źródła „{zrodlo}” bez numeru KSeF (D_12). "
                "Faktura czeka na numer KSeF (dosyłka offline): nie wpisuj pliku, dopóki go nie ma.",
                "brak_nr_ksef",
            )
        ksef = str(nr_ksef) if nr_ksef else None

    zapisy: list[ZapisKr] = []
    wn = 0
    for w in grupa:
        opis = str(w["zapis_opis"] or opis_dekretu).strip()
        if not opis:
            raise _odmow(f"Zapis {w['lp']} dekretu nr {numer} nie ma opisu (Z_2).", "opis_zapisu_pusty")
        if len(opis) > _MAX_OPIS_ZAPISU:
            raise _odmow(f"Opis zapisu {w['lp']} dekretu nr {numer} ma więcej niż 512 znaków.", "opis_zapisu_za_dlugi")
        kwota = int(w["kwota_grosze"])
        if w["strona"] == "Wn":
            wn += kwota
        zapisy.append(
            ZapisKr(lp=int(w["lp"]), opis=opis, konto=str(w["konto_numer"]),
                    strona=str(w["strona"]), kwota_grosze=kwota)
        )
    return DekretKr(
        numer=numer,
        nr_w_dzienniku=int(glowny["nr_w_dzienniku"]),
        kontrahent=kontrahent,
        d_4=d_4,
        d_5=d_5,
        d_6=date.fromisoformat(str(glowny["data_operacji"])),
        d_7=d_7,
        d_8=zaksiegowano,
        d_9=_osoba_d_9(glowny, numer, osoba_domyslna),
        d_10=opis_z_numerem,
        d_11_grosze=wn,
        d_12_ksef=ksef,
        zapisy=tuple(zapisy),
    )


def _komunikat_bez_odpowiedzi(okres: OkresObrotowy, wpisy: list[podatki_cit.RoznicaPodatkowa]) -> str:
    """Odmowa z numerami wpisów i poleceniem dla każdego. Program nie zgaduje pola: przychód bez charakteru
    to K_1 albo K_2, koszt bez roku to K_6 albo K_8, a od tego zależy, co trafi do urzędu."""
    linie = []
    for w in wpisy:
        if w.rodzaj == "przychod_niepodatkowy":
            linie.append(
                f"nr {w.id}: przychód niepodatkowy bez charakteru. Odpowiedz: `cit roznica uzupelnij --id {w.id} "
                "--charakter trwaly` (K_1) albo `--charakter przejsciowy` (K_2)"
            )
        else:
            linie.append(
                f"nr {w.id}: koszt spoza ksiąg bez odpowiedzi. Odpowiedz: `cit roznica uzupelnij --id {w.id} "
                "--rok-ujecia-w-ksiegach RRRR` (K_6, ujęty w księgach lat ubiegłych) albo "
                f"`cit roznica uzupelnij --id {w.id} --nieujety-w-ksiegach` (K_8, nieujęty w księgach tego okresu)"
            )
    return (
        f"W okresie „{okres.nazwa}” są wpisy ewidencji różnic sprzed rozróżnienia bez odpowiedzi. "
        "Bez niej nie wiadomo, które pole pliku je niesie. Odpowiedz na każdy wpis: "
        + "; ".join(linie)
        + ". Tę samą odpowiedź można wpisać też w oknie: Podatek CIT, zakładka „Różnice”, "
        "wybierz okres obrotowy na liście, zaznacz wpis w tabeli „Ewidencja różnic” i naciśnij "
        "„Uzupełnij odpowiedź…”. Na stronie: Podatek CIT, w sekcji „Zestawienie roczne (dane do CIT-8)” "
        "wybierz okres obrotowy i naciśnij „Pobierz zestawienie roczne”; pod tabelą w sekcji „Ewidencja różnic” "
        "jest „Odpowiedź na wpis sprzed rozróżnienia” z przyciskiem „Zapisz odpowiedź”."
    )


def _rpd(conn: sqlite3.Connection, okres: OkresObrotowy) -> tuple[dict[str, int], list[str]]:
    bez_odpowiedzi = podatki_cit.roznice_bez_odpowiedzi(conn, okres_id=okres.id)
    if bez_odpowiedzi:
        raise _odmow(_komunikat_bez_odpowiedzi(okres, bez_odpowiedzi), "roznica_bez_odpowiedzi")
    dochod = podatki_cit.dochod_podatkowy(conn, okres=okres, na_dzien=okres.data_do)
    rpd = {pole: 0 for pole in POLA_RPD}
    ostrzezenia: list[str] = []
    for korekta in dochod.korekty:
        pole = _pole_korekty(korekta.rodzaj, korekta.kierunek, korekta.charakter, korekta.rok_ujecia_w_ksiegach)
        rpd[pole] += korekta.kwota_grosze
        if korekta.rodzaj == "nkup" and OSTRZEZENIE_NKUP not in ostrzezenia:
            ostrzezenia.append(OSTRZEZENIE_NKUP)
        if (
            korekta.rodzaj == "koszt_podatkowy_spoza_ksiag"
            and korekta.rok_ujecia_w_ksiegach is None
            and OSTRZEZENIE_KOSZT_SPOZA_KSIEG not in ostrzezenia
        ):
            ostrzezenia.append(OSTRZEZENIE_KOSZT_SPOZA_KSIEG)
        if korekta.rodzaj == podatki_cit.RODZAJ_AMORTYZACJA and OSTRZEZENIE_AMORTYZACJA not in ostrzezenia:
            ostrzezenia.append(OSTRZEZENIE_AMORTYZACJA)
    return rpd, ostrzezenia


def stan_rpd(conn: sqlite3.Connection, okres: OkresObrotowy) -> dict[str, int]:
    """Pola RPD w groszach z ewidencji i amortyzacji.

    Odmawia, gdy wpis ewidencji różnic czeka na odpowiedź (charakter albo rok ujęcia), a także wtedy, gdy
    składnik bez stawki bilansowej ma koszt podatkowy w okresie, tak jak zaliczka CIT. Potwierdzenie zer nie
    wymaga pełnej konfiguracji, ale tej stawki wymaga."""
    return _rpd(conn, okres)[0]


def zbierz(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    podmiot: Podmiot,
    sciezka_xsd: Path,
    osoba_domyslna: Callable[[], str],
    znacznik_est: bool = False,
) -> DaneKrPd:
    """Dane pliku za okres albo odmowa z przyczyną. Bez zapisu do bazy.

    `osoba_domyslna` daje `[firma] osoba_odpowiedzialna` dla dekretów bez osoby; wołana tylko przy takim dekrecie.
    """
    _sprawdz_okres(conn, okres)
    konta = _konta(conn)
    zois = _zois(conn, okres, konta, _enum_znacznikow(sciezka_xsd))
    dzienniki = _dzienniki(conn, okres, osoba_domyslna)

    # Dziennik i ZOiS liczą to samo, więc sumy muszą się zgadzać. Różnica
    # oznacza błąd spójności w danych, a nie coś do naprawienia w pliku.
    suma_wn_dziennika = sum(z.kwota_grosze for d in dzienniki for z in d.zapisy if z.strona == "Wn")
    suma_obrotow_wn = sum(w.obroty_wn_grosze for w in zois)
    if suma_wn_dziennika != suma_obrotow_wn:
        raise _odmow(
            f"Suma Wn w dzienniku ({_grosze_na_tekst(suma_wn_dziennika)}) różni się od sumy "
            f"obrotów Wn w ZOiS ({_grosze_na_tekst(suma_obrotow_wn)}). Plik nie zostanie "
            "zbudowany, dopóki księgi się nie zgadzają.",
            "niezgodnosc_dziennik_zois",
        )

    rpd, ostrzezenia_rpd = _rpd(conn, okres)
    kontrahenci = tuple(sorted({d.kontrahent for d in dzienniki if d.kontrahent}, key=lambda k: k.kod))
    zera = tuple(pole for pole in POLA_RPD if rpd[pole] == 0)
    return DaneKrPd(
        okres_id=okres.id,
        okres_od=okres.data_od,
        okres_do=okres.data_do,
        podmiot=podmiot,
        kontrahenci=kontrahenci,
        zois=zois,
        dzienniki=dzienniki,
        rpd_grosze=rpd,
        zera=zera,
        ostrzezenia=(OSTRZEZENIE_VAT_KWARTALNY, *ostrzezenia_rpd),
        znacznik_est=znacznik_est,
    )


def _el(parent: etree._Element, tag: str, tekst: object = None, **atrybuty: str) -> etree._Element:
    e = etree.SubElement(parent, tag, **atrybuty)
    if tekst is not None:
        e.text = str(tekst)
    return e


def _adres(podmiot_el: etree._Element, siedziba: Siedziba) -> None:
    adres = etree.SubElement(podmiot_el, "Adres")
    pol = etree.SubElement(adres, "AdresPol")
    _el(pol, f"{{{ETD}}}KodKraju", "PL")
    _el(pol, f"{{{ETD}}}Wojewodztwo", siedziba.wojewodztwo)
    _el(pol, f"{{{ETD}}}Powiat", siedziba.powiat)
    _el(pol, f"{{{ETD}}}Gmina", siedziba.gmina)
    if siedziba.ulica:
        _el(pol, f"{{{ETD}}}Ulica", siedziba.ulica)
    _el(pol, f"{{{ETD}}}NrDomu", siedziba.nr_domu)
    if siedziba.nr_lokalu:
        _el(pol, f"{{{ETD}}}NrLokalu", siedziba.nr_lokalu)
    _el(pol, f"{{{ETD}}}Miejscowosc", siedziba.miejscowosc)
    _el(pol, f"{{{ETD}}}KodPocztowy", siedziba.kod_pocztowy)


def buduj_xml(dane: DaneKrPd, *, kod_urzedu: str, data_wytworzenia: datetime, korekta: bool = False) -> bytes:
    """Plik JPK_KR_PD(1). `data_wytworzenia` jest parametrem, nie zegarem,
    dzięki czemu wynik jest deterministyczny. `korekta` ustawia CelZlozenia 2
    (korekta złożonego już pliku), a bez niego plik jest złożeniem pierwszym."""
    root = etree.Element("JPK", nsmap={None: TNS, "etd": ETD, "kus": KUS})

    naglowek = etree.SubElement(root, "Naglowek")
    _el(naglowek, "KodFormularza", "JPK_KR_PD", kodSystemowy="JPK_KR_PD (1)", wersjaSchemy="1-1")
    _el(naglowek, "WariantFormularza", "1")
    _el(naglowek, "CelZlozenia", "2" if korekta else "1")
    _el(naglowek, "DataWytworzeniaJPK", czas_utc(data_wytworzenia).strftime("%Y-%m-%dT%H:%M:%SZ"))
    _el(naglowek, "DataOd", dane.okres_od.isoformat())
    _el(naglowek, "DataDo", dane.okres_do.isoformat())
    _el(naglowek, "RokDataOd", dane.okres_od.isoformat())
    _el(naglowek, "RokDataDo", dane.okres_do.isoformat())
    _el(naglowek, "DomyslnyKodWaluty", "PLN")
    _el(naglowek, "KodUrzedu", kod_urzedu)

    podmiot = dane.podmiot
    podmiot1 = etree.SubElement(root, "Podmiot1")
    identyfikator = etree.SubElement(podmiot1, "IdentyfikatorPodmiotu")
    _el(identyfikator, f"{{{ETD}}}NIP", podmiot.nip)
    _el(identyfikator, f"{{{ETD}}}PelnaNazwa", podmiot.nazwa)
    if podmiot.regon:
        _el(identyfikator, f"{{{ETD}}}REGON", podmiot.regon)
    _adres(podmiot1, podmiot.siedziba)
    if dane.znacznik_est:
        _el(podmiot1, "Znacznik_EST", "1")

    for kontrahent_kr in dane.kontrahenci:
        kontrahent = etree.SubElement(root, "Kontrahent")
        _el(kontrahent, "T_1", kontrahent_kr.kod)
        _el(kontrahent, "T_2", kontrahent_kr.kod_kraju)
        _el(kontrahent, "T_3", kontrahent_kr.numer)

    zois = etree.SubElement(root, "ZOiS")
    for w in dane.zois:
        wiersz = etree.SubElement(zois, "ZOiS7")
        _el(wiersz, "S_1", w.konto)
        _el(wiersz, "S_2", w.nazwa)
        _el(wiersz, "S_3", w.nadrzedne)
        _el(wiersz, "S_4", _grosze_na_tekst(w.bo_wn_grosze))
        _el(wiersz, "S_5", _grosze_na_tekst(w.bo_ma_grosze))
        _el(wiersz, "S_6", _grosze_na_tekst(w.obroty_wn_grosze))
        _el(wiersz, "S_7", _grosze_na_tekst(w.obroty_ma_grosze))
        _el(wiersz, "S_8", _grosze_na_tekst(w.obroty_wn_grosze))
        _el(wiersz, "S_9", _grosze_na_tekst(w.obroty_ma_grosze))
        _el(wiersz, "S_10", _grosze_na_tekst(w.saldo_wn_grosze))
        _el(wiersz, "S_11", _grosze_na_tekst(w.saldo_ma_grosze))
        _el(wiersz, "S_12_1", w.znacznik)

    # D_1 to ciągły numer dziennika z `nr_w_dzienniku_sql`, ten sam co w dzienniku i eksporcie księgi.
    for d in dane.dzienniki:
        dziennik = etree.SubElement(root, "Dziennik")
        _el(dziennik, "D_1", str(d.nr_w_dzienniku))
        _el(dziennik, "D_2", "Dziennik")
        if d.kontrahent:
            _el(dziennik, "D_3", d.kontrahent.kod)
        _el(dziennik, "D_4", d.d_4)
        _el(dziennik, "D_5", d.d_5)
        _el(dziennik, "D_6", d.d_6.isoformat())
        _el(dziennik, "D_7", d.d_7.isoformat())
        _el(dziennik, "D_8", d.d_8.isoformat())
        _el(dziennik, "D_9", d.d_9)
        _el(dziennik, "D_10", d.d_10)
        _el(dziennik, "D_11", _grosze_na_tekst(d.d_11_grosze))
        if d.d_12_ksef:
            _el(dziennik, "D_12", d.d_12_ksef)
        for z in d.zapisy:
            kontoz = etree.SubElement(dziennik, "KontoZapis")
            _el(kontoz, "Z_1", str(z.lp))
            _el(kontoz, "Z_2", z.opis)
            _el(kontoz, "Z_3", z.konto)
            kwota = _grosze_na_tekst(z.kwota_grosze)
            _el(kontoz, "Z_4" if z.strona == "Wn" else "Z_7", kwota)

    wn_suma = sum(z.kwota_grosze for d in dane.dzienniki for z in d.zapisy if z.strona == "Wn")
    ma_suma = sum(z.kwota_grosze for d in dane.dzienniki for z in d.zapisy if z.strona == "Ma")
    liczba_zapisow = sum(len(d.zapisy) for d in dane.dzienniki)
    ctrl = etree.SubElement(root, "Ctrl")
    _el(ctrl, "C_1", str(len(dane.dzienniki)))
    _el(ctrl, "C_2", _grosze_na_tekst(sum(d.d_11_grosze for d in dane.dzienniki)))
    _el(ctrl, "C_3", str(liczba_zapisow))
    _el(ctrl, "C_4", _grosze_na_tekst(wn_suma))
    _el(ctrl, "C_5", _grosze_na_tekst(ma_suma))

    rpd = etree.SubElement(root, "RPD")
    for pole in POLA_RPD:
        _el(rpd, pole, _grosze_na_tekst(dane.rpd_grosze[pole]))

    return do_bajtow(root)


def podglad(bajty: bytes) -> PodgladKrPd:
    """Stan pliku z samego pliku: liczba wierszy, sumy kontrolne wobec zapisów."""
    drzewo = etree.fromstring(bajty)
    przestrzen = {"t": TNS}
    dzienniki = drzewo.findall("t:Dziennik", przestrzen)
    zapisy = drzewo.findall("t:Dziennik/t:KontoZapis", przestrzen)
    suma_d_11 = sum((Decimal(d.findtext("t:D_11", namespaces=przestrzen)) for d in dzienniki), Decimal("0"))
    suma_z_4 = sum(
        (Decimal(z.findtext("t:Z_4", namespaces=przestrzen)) for z in zapisy if z.find("t:Z_4", przestrzen) is not None),
        Decimal("0"),
    )
    suma_z_7 = sum(
        (Decimal(z.findtext("t:Z_7", namespaces=przestrzen)) for z in zapisy if z.find("t:Z_7", przestrzen) is not None),
        Decimal("0"),
    )
    ctrl = drzewo.find("t:Ctrl", przestrzen)
    c = {k: ctrl.findtext(f"t:{k}", namespaces=przestrzen) for k in ("C_1", "C_2", "C_3", "C_4", "C_5")}
    rpd = {pole: Decimal(drzewo.findtext(f"t:RPD/t:{pole}", namespaces=przestrzen)) for pole in POLA_RPD}
    s_6 = sum((Decimal(w.findtext("t:S_6", namespaces=przestrzen)) for w in drzewo.findall("t:ZOiS/t:ZOiS7", przestrzen)), Decimal("0"))
    s_7 = sum((Decimal(w.findtext("t:S_7", namespaces=przestrzen)) for w in drzewo.findall("t:ZOiS/t:ZOiS7", przestrzen)), Decimal("0"))

    niezgodnosci: list[str] = []
    if int(c["C_1"]) != len(dzienniki):
        niezgodnosci.append(f"C_1={c['C_1']}, w pliku dekretów {len(dzienniki)}")
    numery_d_1 = [d.findtext("t:D_1", namespaces=przestrzen) for d in dzienniki]
    if numery_d_1 != [str(n) for n in range(1, len(dzienniki) + 1)]:
        niezgodnosci.append(f"D_1 nie idzie kolejno od 1: {numery_d_1}")
    if int(c["C_3"]) != len(zapisy):
        niezgodnosci.append(f"C_3={c['C_3']}, w pliku zapisów {len(zapisy)}")
    if Decimal(c["C_2"]) != suma_d_11:
        niezgodnosci.append(f"C_2={c['C_2']} wobec sumy D_11={suma_d_11}")
    if Decimal(c["C_4"]) != suma_z_4 or suma_z_4 != s_6:
        niezgodnosci.append(f"C_4={c['C_4']}, suma Z_4={suma_z_4}, suma S_6={s_6}")
    if Decimal(c["C_5"]) != suma_z_7 or suma_z_7 != s_7:
        niezgodnosci.append(f"C_5={c['C_5']}, suma Z_7={suma_z_7}, suma S_7={s_7}")

    return PodgladKrPd(
        okres_od=drzewo.findtext("t:Naglowek/t:DataOd", namespaces=przestrzen) or "",
        okres_do=drzewo.findtext("t:Naglowek/t:DataDo", namespaces=przestrzen) or "",
        kod_urzedu=drzewo.findtext("t:Naglowek/t:KodUrzedu", namespaces=przestrzen) or "",
        liczba_dekretow=len(dzienniki),
        liczba_zapisow=len(zapisy),
        suma_d_11=suma_d_11,
        suma_z_4=suma_z_4,
        suma_z_7=suma_z_7,
        c_1=int(c["C_1"]),
        c_2=Decimal(c["C_2"]),
        c_3=int(c["C_3"]),
        c_4=Decimal(c["C_4"]),
        c_5=Decimal(c["C_5"]),
        rpd=rpd,
        niezgodnosci=tuple(niezgodnosci),
    )
