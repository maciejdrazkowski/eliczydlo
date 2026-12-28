"""Faktura zakupu spoza KSeF od zagranicznego usługodawcy: import usług
(migracja 0050).

Usługa od podatnika z innego kraju, świadczona na rzecz firmy, ma miejsce
świadczenia w Polsce (art. 28b ust. 1 ustawy o VAT), a podatnikiem jest
nabywca (art. 17 ust. 1 pkt 4). Stąd wiersze po obu stronach ewidencji
JPK_V7M:

- sprzedażowa strona (`rejestr_vat_import_uslug`): K_29/K_30 dla usługodawcy
  z państwa członkowskiego UE (podatnik podatku od wartości dodanej, do
  którego stosuje się art. 28b), K_27/K_28 dla usługodawcy spoza UE;
- zakupowa strona (`rejestr_vat_zakup`): K_42 podstawa, K_43 VAT po prawie do
  odliczenia wybranym przy zapisie faktury (art. 86 ust. 2 pkt 4 lit. a, ust. 10,
  ust. 10b pkt 3, art. 86a, art. 88, art. 90). Bez prawa wiersz zakupu nie wchodzi
  do K_42/K_43. Saldo P_51 zmienia się o VAT nieodliczony: P_38 rośnie o cały
  podatek, a P_48 o VAT odliczony.

Dwa dni i dwa kursy. Dzień obowiązku podatkowego to wcześniejsza z dat
wykonania usługi i zapłaty (art. 19a ust. 1 i 8; `podatki.momenty`). Od niego
zależy miesiąc JPK i kurs VAT (ostatni dzień roboczy przed tym dniem, art. 31a
ust. 1). Kurs kosztu PIT to kurs z dnia przed wystawieniem faktury (art. 11a ust. 2
ustawy o PIT). Te dwa dni mogą się różnić.

Od 1.01.2027 zwolnienie u usługodawcy (art. 43 ust. 1 albo art. 113a ust. 1)
wyłącza import: art. 17 ust. 1k ustawy o VAT. Wtedy nie ma wierszy JPK.

Moduł niczego nie zgaduje: kurs i numer tabeli NBP podaje użytkownik (program
nie ma dostępu do NBP), kraj i numer usługodawcy rozstrzygają o grupie pól,
a przy każdej wątpliwości jest odmowa z komunikatem. Nie pisze do `kpir_wpis`
(reguła 4 testu architektury) — koszt w księdze zapisuje `kpir.model`, a obie
mutacje łączy w jednej transakcji `uslugi.zakupy_zagraniczne`."""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import procent_stawki
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki.momenty import data_obowiazku_vat
from eliczydlo.rejestr_vat import model as rv

_GROSZ = Decimal("0.01")

#: Stawki podatku należnego z importu usług (art. 28b + art. 41 ust. 1 ustawy o VAT).
#: Procent bierze się z rejestru na dzień obowiązku podatkowego, a podstawą jest kwota
#: w złotych po kursie NBP. Stawki wybiera użytkownik przy zapisie: program nie zakłada
#: żadnej, a inna wartość (np. zw) to odmowa.
STAWKI_IMPORTU_USLUG: tuple[str, ...] = ("23", "8", "5")

#: Od tej daty obowiązku podatkowego pytamy o zwolnienie u usługodawcy: art. 17
#: ust. 1k ustawy o VAT (wprowadzony ustawą z 4.09.2026, Dz.U. poz. 1270) działa
#: od 1 stycznia 2027 r.
DATA_ZWOLNIENIA_ART_17_1K = date(2027, 1, 1)

#: Państwa członkowskie UE poza Polską (kod ISO 3166-1 alfa-2). Polska jest
#: wyłączona: usługa od polskiego podatnika to faktura krajowa (KSeF), nie
#: import usług.
KRAJE_UE = frozenset(
    "AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PT RO SK SI ES SE".split()
)

#: Przedrostek numeru VAT UE tam, gdzie różni się od kodu ISO (Grecja: EL).
_PREFIKS_VAT_UE = {"GR": "EL"}

#: Numer tabeli kursów średnich NBP typu A, np. `173/A/NBP/2026`.
_TABELA_NBP = re.compile(r"\d{1,3}/A/NBP/\d{4}")
_KOD_WALUTY = re.compile(r"[A-Z]{3}")
_NR_IDENTYFIKACYJNY = re.compile(r"[A-Z0-9]{2,50}")

#: Wpis „brak numeru” usługodawcy, tak jak w JPK (`NrDostawcy` = BRAK, zob. `rejestr_vat/README.md`).
#: Usługodawca z UE bez numeru VAT UE nie jest podatnikiem VAT UE, więc BRAK idzie do K_27/K_28.
BEZ_NUMERU = "BRAK"

#: Prefiks sztucznego numeru KSeF, który odróżnia wiersz od faktur z KSeF i daje
#: UNIQUE na (numer VAT dostawcy, numer faktury).
PREFIKS_NR_KSEF = "POZA-KSEF/"


@dataclass(frozen=True)
class Dostawca:
    kraj: str
    #: Numer tak, jak stoi na fakturze (wielkie litery, bez spacji i myślników).
    nr_vat: str
    #: `KodKrajuNadaniaTIN` w JPK; `None` dla usługodawcy spoza UE, bo numer
    #: spoza UE (np. identyfikator OSS „EU123456789") nie ma kodu kraju ze
    #: słownika schemy.
    kod_kraju_tin: str | None
    #: `NrKontrahenta`/`NrDostawcy` w JPK — „wyłącznie kod cyfrowo-literowy",
    #: czyli bez kodu kraju, gdy ten idzie osobnym elementem.
    nr_bez_kodu: str
    z_ue: bool


def buduj_nr_ksef_techniczny(dostawca: Dostawca, nazwa_dostawcy: str, numer_faktury: str) -> str:
    """Sztuczny numer KSeF wiersza spoza KSeF; daje UNIQUE na usługodawcy i numerze faktury.

    Przy numerze VAT wystarcza numer dostawcy. Wpis BRAK jest taki sam u wszystkich usługodawców bez numeru,
    więc dokładamy kraj i nazwę po normalizacji (bez spacji, znaków i wielkości liter). Dwie firmy z tym samym
    numerem faktury nie kolidują, a ta sama firma nadal trafia na duplikat."""
    if dostawca.nr_vat == BEZ_NUMERU:
        nazwa_znormalizowana = re.sub(r"[\W_]", "", nazwa_dostawcy).upper()
        return f"{PREFIKS_NR_KSEF}{BEZ_NUMERU}/{dostawca.kraj}/{nazwa_znormalizowana}/{numer_faktury}"
    return f"{PREFIKS_NR_KSEF}{dostawca.nr_vat}/{numer_faktury}"


def _kraj_uslugodawcy(kraj: str) -> str:
    """Kod kraju ISO usługodawcy. Grecja to GR: EL jest przedrostkiem numeru VAT UE, nie kodem kraju,
    więc kraj EL program odrzuca, zamiast wpisać go do kol. 5 i do JPK_PKPiR."""
    kraj_n = (kraj or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", kraj_n):
        raise NieprawidloweDaneError(
            f"Kraj usługodawcy {kraj!r} to nie dwuliterowy kod ISO (np. IE, US, DE).", kod="rejestr_vat.zakup_poza_ksef"
        )
    if kraj_n == "PL":
        raise NieprawidloweDaneError(
            "Usługodawca z Polski nie jest importem usług: jego faktura idzie przez "
            "KSeF (`ksef pull`), a nie przez ręczne dodanie faktury spoza KSeF.", kod="rejestr_vat.zakup_poza_ksef"
        )
    if kraj_n == "EL":
        raise NieprawidloweDaneError(
            "Kraj usługodawcy z Grecji to GR (kod ISO). EL to przedrostek numeru VAT UE, np. EL123456789.",
            kod="rejestr_vat.zakup_poza_ksef",
        )
    return kraj_n


def klasyfikuj_dostawce(kraj: str, nr_vat: str) -> Dostawca:
    """Rozstrzyga, czy usługodawca jest podatnikiem VAT z UE (K_29/K_30), czy
    spoza UE (K_27/K_28), wyłącznie z kraju i numeru podanych przez
    użytkownika."""
    kraj_n = _kraj_uslugodawcy(kraj)
    nr = re.sub(r"[\s.\-]", "", nr_vat or "").upper()
    if not _NR_IDENTYFIKACYJNY.fullmatch(nr):
        raise NieprawidloweDaneError(
            f"Numer VAT / identyfikacyjny usługodawcy {nr_vat!r} jest pusty albo ma znaki "
            "inne niż litery i cyfry. Przepisz go z faktury (np. IE1234567FA).", kod="rejestr_vat.zakup_poza_ksef"
        )
    if kraj_n in KRAJE_UE:
        prefiks = _PREFIKS_VAT_UE.get(kraj_n, kraj_n)
        if not nr.startswith(prefiks) or len(nr) <= len(prefiks):
            raise NieprawidloweDaneError(
                f"Usługodawca z kraju {kraj_n} (UE) musi mieć numer VAT UE z przedrostkiem "
                f"{prefiks} (np. {prefiks}1234567), a podano {nr_vat!r}. Bez numeru VAT UE "
                "program nie rozstrzyga, czy to podatnik, więc nie wybiera K_29/K_30 za "
                "użytkownika.", kod="rejestr_vat.zakup_poza_ksef"
            )
        return Dostawca(kraj_n, nr, prefiks, nr[len(prefiks):], True)
    return Dostawca(kraj_n, nr, None, nr, False)


def _klasyfikuj_dostawce_importu(kraj: str, nr_vat: str) -> Dostawca:
    """`klasyfikuj_dostawce` z wyborem „faktura bez numeru usługodawcy” (wpis BRAK).

    Wpis BRAK to decyzja człowieka, program nie uzupełnia numeru sam. Dotyczy tylko importu
    usług: WNT i dostawa towaru wymagają numeru VAT UE, więc tam BRAK nie przechodzi."""
    kraj_n = (kraj or "").strip().upper()
    nr = re.sub(r"[\s.\-]", "", nr_vat or "").upper()
    if re.fullmatch(r"[A-Z]{2}", kraj_n) and kraj_n not in ("PL", "EL") and nr == BEZ_NUMERU:
        return Dostawca(kraj_n, BEZ_NUMERU, None, BEZ_NUMERU, False)
    if re.fullmatch(r"[A-Z]{2}", kraj_n) and kraj_n != "PL" and not nr:
        raise NieprawidloweDaneError(
            "Podaj numer identyfikacyjny usługodawcy z faktury. Gdy faktura go nie ma, wpisz BRAK, "
            "ale tylko wtedy, gdy usługodawca nie ma numeru VAT UE (nie jest podatnikiem VAT UE): "
            "wiersz wtedy idzie do K_27/K_28. Program nie zgaduje, czy to podatnik.",
            kod="rejestr_vat.zakup_poza_ksef",
        )
    return klasyfikuj_dostawce(kraj, nr_vat)


def kol5_bez_numeru(kraj: str) -> str:
    """Kol. 5 KPiR i JPK_PKPiR dla usługodawcy z wpisem BRAK: sam kod kraju ISO, bez numeru.

    Jedna reguła dla obu wpisów (`kpir/model.py` i `jpk/pkpir.py`), żeby KPiR i JPK nie rozjechały się
    przy tym samym dostawcy. Kraj był już sprawdzony przy zapisie faktury (`_klasyfikuj_dostawce_importu`)."""
    return (kraj or "").strip().upper()


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _data(nazwa: str, tekst: str) -> date:
    try:
        return date.fromisoformat(tekst)
    except (TypeError, ValueError):
        raise NieprawidloweDaneError(
            f"{nazwa} {tekst!r} nie jest datą w formacie RRRR-MM-DD.", kod="rejestr_vat.zakup_poza_ksef"
        ) from None


def _data_wykonania(tekst: str) -> date:
    if not (tekst or "").strip():
        raise NieprawidloweDaneError(
            "Podaj datę wykonania usługi. Bez niej nie ustalę dnia obowiązku podatkowego "
            "(art. 19a ust. 1 ustawy o VAT), a od niego zależy miesiąc JPK i kurs VAT.",
            kod="rejestr_vat.zakup_poza_ksef",
        )
    return _data("Data wykonania usługi", tekst)


def zaplata_z_tekstu(tekst: str) -> date | None:
    """Pusta data zapłaty to faktura jeszcze niezapłacona: wtedy obowiązek przypada z wykonaniem usługi
    (art. 19a ust. 1), a nie z datą faktury. Wpisanie daty wystawienia w to pole dałoby zły dzień."""
    czysty = (tekst or "").strip()
    if not czysty:
        return None
    return _data("Data zapłaty", czysty)


def dzien_obowiazku(data_wykonania: str, data_wystawienia: str, data_zaplaty: str) -> date:
    """Dzień powstania obowiązku podatkowego importu usług: wcześniejsza z dat
    wykonania i zapłaty (art. 19a ust. 1 i 8). Pusta zapłata znaczy brak zapłaty: wtedy liczy się
    sama data wykonania. Kurs VAT bierze się z ostatniego dnia roboczego przed tym dniem.

    Reguła zakłada, że importu nie dotyczy usługa budowlana: art. 19a ust. 5 pkt 3
    lit. a (obowiązek z chwilą wystawienia faktury) wymagałby osobnego znacznika,
    którego program dziś nie ma. Taka faktura wymaga ręcznego sprawdzenia."""
    # Nabywca importu to nasza firma, podatnik z NIP. Import nie jest budowlany, więc rodzaj nabywcy nie
    # zmienia wyniku; wartość jest tu wymagana przez `data_obowiazku_vat`.
    return data_obowiazku_vat(
        _data_wykonania(data_wykonania),
        _data("Data wystawienia", data_wystawienia),
        usluga_budowlana=False,
        nabywca_rodzaj_id="nip",
        data_zaplaty=zaplata_z_tekstu(data_zaplaty),
    )


@dataclass(frozen=True)
class ZakupPozaKSeF:
    """Zwalidowana i przeliczona faktura spoza KSeF, gotowa do zapisu."""

    numer_faktury: str
    nazwa_dostawcy: str
    dostawca: Dostawca
    data_wystawienia: date
    #: None, gdy faktura jeszcze nie jest zapłacona; obowiązek wtedy przypada z datą wykonania.
    data_zaplaty: date | None
    data_wykonania: date
    #: Dzień obowiązku podatkowego VAT: wcześniejsza z dat wykonania i zapłaty.
    data_obowiazku: date
    waluta: str
    netto: Decimal
    vat_obcy: Decimal
    #: Kurs kosztu PIT (dzień przed wystawieniem).
    kurs: Decimal | None
    tabela_nbp: str | None
    #: Kurs VAT (dzień przed obowiązkiem); `None` przy PLN i przy zwolnieniu.
    kurs_vat: Decimal | None
    tabela_vat: str | None
    #: Zwolnienie u usługodawcy (art. 17 ust. 1k); `None` przed 1.01.2027.
    usluga_zwolniona: bool | None
    #: Stawka importu (`STAWKI_IMPORTU_USLUG`); `None` przy zwolnieniu u usługodawcy.
    stawka: str | None
    vat_obcy_do_kosztow: bool | None
    opis: str | None
    netto_pln: Decimal
    vat_obcy_pln: Decimal
    #: Podstawa VAT importu w złotych po kursie VAT; `None` przy zwolnieniu.
    netto_vat_pln: Decimal | None
    #: VAT należny z importu (= naliczony); `None` przy zwolnieniu.
    podatek_import_pln: Decimal | None
    #: Prawo do odliczenia z importu; `None` przy zwolnieniu u usługodawcy.
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None
    proporcja_odliczenia: Decimal | None
    #: VAT wchodzący do K_43 po prawie do odliczenia; `None` przy zwolnieniu i przy 'brak'.
    vat_do_odliczenia_pln: Decimal | None
    #: Adres dostawcy z faktury (K_5B w JPK_PKPiR); `None`, gdy go nie podano. Usługa wymaga go dla kraju innego niż PL.
    adres_dostawcy: str | None = None

    @property
    def brutto(self) -> Decimal:
        return self.netto + self.vat_obcy

    @property
    def ma_import_vat(self) -> bool:
        return self.usluga_zwolniona is not True

    @property
    def vat_nieodliczony_pln(self) -> Decimal:
        """VAT importu, którego nie odliczasz: cały, gdy `brak`, część przy częściowym prawie.
        Idzie do kosztu KPiR albo wartości początkowej środka (art. 23 ust. 1 pkt 43 lit. a
        ustawy o PIT). Bez importu VAT nie ma nic do wliczenia."""
        if self.podatek_import_pln is None:
            return Decimal("0")
        if self.vat_do_odliczenia_pln is None:
            return self.podatek_import_pln
        return self.podatek_import_pln - self.vat_do_odliczenia_pln

    @property
    def koszt_pln(self) -> Decimal:
        """Koszt w złotych przed progiem środka: netto po kursie, polski VAT sprzedawcy
        tylko wtedy, gdy użytkownik wprost tak wybrał (art. 23 ust. 1 pkt 43 lit. a tiret
        drugie ustawy o PIT), plus VAT importu, którego nie odliczasz."""
        koszt = self.netto_pln + self.vat_nieodliczony_pln
        if self.vat_obcy_do_kosztow:
            koszt += self.vat_obcy_pln
        return koszt

    @property
    def nr_ksef_techniczny(self) -> str:
        return buduj_nr_ksef_techniczny(self.dostawca, self.nazwa_dostawcy, self.numer_faktury)


def przygotuj(
    *,
    numer_faktury: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    adres_dostawcy: str | None = None,
    data_wystawienia: str,
    data_wykonania: str,
    data_zaplaty: str,
    waluta: str,
    kwota_netto: Decimal,
    kwota_vat_obcego: Decimal = Decimal("0"),
    kurs: Decimal | None = None,
    tabela_nbp: str | None = None,
    kurs_vat: Decimal | None = None,
    tabela_vat: str | None = None,
    usluga_zwolniona: bool | None = None,
    vat_obcy_do_kosztow: bool | None = None,
    opis: str | None = None,
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None = None,
    proporcja_odliczenia: Decimal | None = None,
    stawka: str | None = None,
    potwierdzenie_art_28b: bool = False,
) -> ZakupPozaKSeF:
    """Waliduje dane faktury spoza KSeF i przelicza je na złote. Nic nie
    zgaduje: brak daty wykonania, kursu, numeru tabeli, stawki (23, 8 albo 5), wyboru co do
    polskiego VAT, prawa do odliczenia albo (od 1.01.2027) odpowiedzi o zwolnieniu u usługodawcy
    to odmowa."""
    numer = (numer_faktury or "").strip()
    nazwa = (nazwa_dostawcy or "").strip()
    adres = (adres_dostawcy or "").strip() or None
    if not numer:
        raise NieprawidloweDaneError("Podaj numer faktury usługodawcy.", kod="rejestr_vat.zakup_poza_ksef")
    if not nazwa:
        raise NieprawidloweDaneError("Podaj nazwę usługodawcy.", kod="rejestr_vat.zakup_poza_ksef")
    dostawca = _klasyfikuj_dostawce_importu(kraj_dostawcy, nr_vat_dostawcy)
    if not potwierdzenie_art_28b:
        raise NieprawidloweDaneError(
            "Potwierdź, że usługa ma miejsce świadczenia w Polsce (art. 28b ust. 1 ustawy o VAT: nabywca w Polsce "
            "jest podatnikiem, a usługa nie należy do wyjątków, np. związanych z nieruchomością, jak hotel za granicą). "
            "Program tego nie zakłada: usługa o innym miejscu świadczenia nie jest importem usług w Polsce i nie wchodzi do JPK.",
            kod="rejestr_vat.zakup_poza_ksef",
        )

    d_wyst = _data("Data wystawienia", data_wystawienia)
    d_wykon = _data_wykonania(data_wykonania)
    d_zapl = zaplata_z_tekstu(data_zaplaty)
    d_obow = dzien_obowiazku(data_wykonania, data_wystawienia, data_zaplaty)

    waluta_n = (waluta or "").strip().upper()
    if not _KOD_WALUTY.fullmatch(waluta_n):
        raise NieprawidloweDaneError(f"Waluta {waluta!r} to nie trzyliterowy kod (np. EUR, USD, PLN).", kod="rejestr_vat.zakup_poza_ksef")
    if kwota_netto <= 0:
        raise NieprawidloweDaneError("Kwota netto musi być większa od zera.", kod="rejestr_vat.zakup_poza_ksef")
    if kwota_vat_obcego < 0:
        raise NieprawidloweDaneError("Kwota VAT z faktury nie może być ujemna.", kod="rejestr_vat.zakup_poza_ksef")

    if d_obow >= DATA_ZWOLNIENIA_ART_17_1K and usluga_zwolniona is None:
        raise NieprawidloweDaneError(
            f"Obowiązek podatkowy powstaje {d_obow.isoformat()}, czyli po 1.01.2027. Podaj, czy "
            "usługa jest zwolniona u usługodawcy (art. 43 ust. 1, art. 113a ust. 1 albo przepisy wydane na podstawie "
            "art. 82 ust. 3 ustawy o VAT). Tak wyłącza import usług (art. 17 ust. 1k), więc wpływa na JPK_V7M.",
            kod="rejestr_vat.zakup_poza_ksef",
        )
    if d_obow < DATA_ZWOLNIENIA_ART_17_1K and usluga_zwolniona is not None:
        raise NieprawidloweDaneError(
            f"Zwolnienie u usługodawcy (art. 17 ust. 1k ustawy o VAT) dotyczy obowiązku od 1.01.2027, "
            f"a ten powstaje {d_obow.isoformat()}. Zostaw pole puste.",
            kod="rejestr_vat.zakup_poza_ksef",
        )
    vat_potrzebny = usluga_zwolniona is not True
    _sprawdz_odliczenie(prawo_do_odliczenia, proporcja_odliczenia, ma_vat=vat_potrzebny)

    tabela = (tabela_nbp or "").strip() or None
    tabela_v = (tabela_vat or "").strip() or None
    if not vat_potrzebny and (kurs_vat is not None or tabela_v is not None):
        raise NieprawidloweDaneError(
            "Usługa zwolniona u usługodawcy nie ma importu VAT, więc kurs VAT jest zbędny. Usuń go.",
            kod="rejestr_vat.zakup_poza_ksef",
        )
    if waluta_n == "PLN":
        if kurs is not None or tabela is not None:
            raise NieprawidloweDaneError(
                "Faktura w PLN nie ma kursu ani tabeli NBP — usuń je albo popraw walutę.", kod="rejestr_vat.zakup_poza_ksef"
            )
        if kurs_vat is not None or tabela_v is not None:
            raise NieprawidloweDaneError(
                "Faktura w PLN nie ma kursu VAT — usuń go albo popraw walutę.", kod="rejestr_vat.zakup_poza_ksef"
            )
        netto_pln = _zaokr(kwota_netto)
        vat_pln = _zaokr(kwota_vat_obcego)
        netto_vat_pln = _zaokr(kwota_netto) if vat_potrzebny else None
    else:
        if kurs is None or tabela is None:
            raise NieprawidloweDaneError(
                f"Faktura w {waluta_n} wymaga kursu średniego NBP i numeru tabeli A z "
                "ostatniego dnia roboczego przed dniem wystawienia faktury (np. 4,3100 i "
                "173/A/NBP/2026). Program nie ma dostępu do NBP i kursu nie zgaduje.", kod="rejestr_vat.zakup_poza_ksef"
            )
        if kurs <= 0:
            raise NieprawidloweDaneError("Kurs NBP musi być większy od zera.", kod="rejestr_vat.zakup_poza_ksef")
        if not _TABELA_NBP.fullmatch(tabela):
            raise NieprawidloweDaneError(
                f"Numer tabeli NBP {tabela!r} nie ma postaci „173/A/NBP/2026” (tabela A kursów "
                "średnich: numer/A/NBP/rok).", kod="rejestr_vat.zakup_poza_ksef"
            )
        netto_pln = _zaokr(kwota_netto * kurs)
        vat_pln = _zaokr(kwota_vat_obcego * kurs)
        if vat_potrzebny:
            if kurs_vat is None or tabela_v is None:
                raise NieprawidloweDaneError(
                    f"Import usług w {waluta_n} wymaga kursu VAT: średniego NBP z ostatniego dnia "
                    f"roboczego przed {d_obow.isoformat()} (dzień obowiązku podatkowego, art. 31a "
                    "ust. 1 ustawy o VAT), z numerem tabeli A (np. 4,2000 i 173/A/NBP/2026). "
                    "Program nie ma dostępu do NBP i kursu nie zgaduje.", kod="rejestr_vat.zakup_poza_ksef"
                )
            if kurs_vat <= 0:
                raise NieprawidloweDaneError("Kurs VAT NBP musi być większy od zera.", kod="rejestr_vat.zakup_poza_ksef")
            if not _TABELA_NBP.fullmatch(tabela_v):
                raise NieprawidloweDaneError(
                    f"Numer tabeli NBP VAT {tabela_v!r} nie ma postaci „173/A/NBP/2026” (tabela A kursów "
                    "średnich: numer/A/NBP/rok).", kod="rejestr_vat.zakup_poza_ksef"
                )
            netto_vat_pln = _zaokr(kwota_netto * kurs_vat)
        else:
            netto_vat_pln = None

    if kwota_vat_obcego > 0 and vat_obcy_do_kosztow is None:
        raise NieprawidloweDaneError(
            f"Na fakturze jest VAT ({kwota_vat_obcego} {waluta_n}) wykazany przez zagraniczną "
            "firmę. Nie podlega odliczeniu (art. 88 ust. 3a pkt 7 ustawy o VAT); do kosztów PIT "
            "wchodzi tylko, gdy wprost tak zdecydujesz (art. 23 ust. 1 pkt 43 lit. a tiret "
            "drugie ustawy o PIT). Wskaż, czy wliczyć go do kosztów.", kod="rejestr_vat.zakup_poza_ksef"
        )
    if kwota_vat_obcego == 0 and vat_obcy_do_kosztow:
        raise NieprawidloweDaneError(
            "Wybrano wliczenie VAT do kosztów, ale na fakturze nie ma kwoty VAT.", kod="rejestr_vat.zakup_poza_ksef"
        )

    if vat_potrzebny:
        if stawka not in STAWKI_IMPORTU_USLUG:
            opis = "Nie podano stawki" if stawka is None else f"Stawka {stawka!r} nie jest stawką importu usługi"
            raise NieprawidloweDaneError(
                f"{opis}. Podaj 23, 8 albo 5 %: program nie zakłada stawki. Inne podstawy (np. zwolnienie) "
                "rozlicz poza programem.",
                kod="rejestr_vat.zakup_poza_ksef",
            )
    elif stawka is not None:
        raise NieprawidloweDaneError(
            "Usługa zwolniona u usługodawcy nie ma importu VAT, więc stawka jest zbędna. Usuń ją.",
            kod="rejestr_vat.zakup_poza_ksef",
        )

    podatek_import = (
        _zaokr(netto_vat_pln * procent_stawki(stawka, d_obow))
        if netto_vat_pln is not None and stawka is not None
        else None
    )
    return ZakupPozaKSeF(
        numer_faktury=numer,
        adres_dostawcy=adres,
        nazwa_dostawcy=nazwa,
        dostawca=dostawca,
        data_wystawienia=d_wyst,
        data_zaplaty=d_zapl,
        data_wykonania=d_wykon,
        data_obowiazku=d_obow,
        waluta=waluta_n,
        netto=kwota_netto,
        vat_obcy=kwota_vat_obcego,
        kurs=kurs,
        tabela_nbp=tabela,
        kurs_vat=kurs_vat,
        tabela_vat=tabela_v,
        usluga_zwolniona=usluga_zwolniona,
        stawka=stawka if vat_potrzebny else None,
        vat_obcy_do_kosztow=vat_obcy_do_kosztow if kwota_vat_obcego > 0 else None,
        opis=(opis or "").strip() or None,
        netto_pln=netto_pln,
        vat_obcy_pln=vat_pln,
        netto_vat_pln=netto_vat_pln,
        podatek_import_pln=podatek_import,
        prawo_do_odliczenia=prawo_do_odliczenia if vat_potrzebny else None,
        proporcja_odliczenia=proporcja_odliczenia if vat_potrzebny else None,
        vat_do_odliczenia_pln=(
            _vat_do_odliczenia(prawo_do_odliczenia, proporcja_odliczenia, podatek_import)
            if podatek_import is not None
            else None
        ),
    )


def _sprawdz_odliczenie(
    prawo: rv.PrawoDoOdliczenia | None, proporcja: Decimal | None, *, ma_vat: bool
) -> None:
    """Prawo do odliczenia z importu tylko tam, gdzie jest VAT (art. 86 ust. 1 i art. 90 ustawy o VAT).
    Brak wyboru to odmowa, nie wartość domyślna."""
    if not ma_vat:
        if prawo is not None or proporcja is not None:
            raise NieprawidloweDaneError(
                "Usługa zwolniona u usługodawcy nie ma importu VAT, więc prawo do odliczenia jest zbędne. Usuń je.",
                kod="rejestr_vat.zakup_poza_ksef",
            )
        return
    if prawo is None:
        raise NieprawidloweDaneError(
            "Wybierz prawo do odliczenia VAT z importu usług: pełne, pojazd 50 % (art. 86a), proporcja "
            "z art. 90 albo brak (art. 88 ustawy o VAT).",
            kod="rejestr_vat.import_uslug_odliczenie",
        )
    if prawo == "czesciowe":
        if proporcja is None or not (Decimal("0") < proporcja < Decimal("1")):
            raise NieprawidloweDaneError(
                "Częściowe prawo do odliczenia wymaga proporcji w przedziale (0, 1): 0,5 dla pojazdu z art. 86a, "
                "proporcja z art. 90 dla pozostałych towarów i usług.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
    elif proporcja is not None:
        raise NieprawidloweDaneError(
            "Proporcja ma sens wyłącznie przy częściowym prawie do odliczenia.",
            kod="rejestr_vat.import_uslug_odliczenie",
        )


def _vat_do_odliczenia(
    prawo: rv.PrawoDoOdliczenia | None, proporcja: Decimal | None, podatek: Decimal
) -> Decimal | None:
    """VAT wchodzący do K_43 po prawie do odliczenia; `None` przy 'brak' (nic nie wchodzi do K_42/K_43).
    Ten sam podział co przy zakupie (`rejestr_vat.model.vat_nieodliczony`)."""
    if prawo is None or prawo == "brak":
        return None
    return podatek - rv.vat_nieodliczony(podatek, prawo, proporcja)


#: Kod odmowy zakupu z prawem do odliczenia, którego VAT przypadłby przed zapłatą na metodzie kasowej.
KOD_KASOWY = "rejestr_vat.kasowy_import"

#: Pola JPK z VAT należnym od WNT. Po nich odmowa poznaje nabycie, które idzie też do informacji VAT-UE.
POLA_WNT = "K_23/K_24"
#: Import towarów z art. 33a. Oba rodzaje nabyć idą tylko do rejestru VAT; import usług i art. 17 księgują też koszt w KPiR.
POLA_IMPORTU_TOWAROW = "K_25/K_26"


def _kwartal(dzien: date) -> tuple[int, int]:
    return dzien.year, (dzien.month - 1) // 3


def kasowy_bez_zaplaty(
    conn: sqlite3.Connection,
    *,
    prawo: rv.PrawoDoOdliczenia | None,
    dzien_obowiazku: date,
    data_zaplaty: date | None,
) -> bool:
    """Czy zakup z tym prawem do odliczenia narusza art. 86 ust. 10e ustawy o VAT. Narusza, gdy podatnik jest na
    metodzie kasowej w dniu obowiązku (`True`; brak odpowiedzi `None` program nie zgaduje) i odliczenie powstałoby
    przed zapłatą: zapłaty nie ma albo leży w późniejszym kwartale. Metoda kasowa rozlicza się kwartalnie, więc
    porównuje się kwartały. Predykat czysto czyta bazę; odmowę przy zapisie i ostrzeżenie JPK opiera się na nim."""
    if prawo is None or prawo == "brak":
        return False
    if podatki_profil.metoda_kasowa_w_dniach(conn, [dzien_obowiazku]) is not True:
        return False
    return data_zaplaty is None or _kwartal(data_zaplaty) > _kwartal(dzien_obowiazku)


def _komunikat_kasowy(*, dzien: date, data_zaplaty: date | None, pola_naleznego: str, opcja_daty: str) -> str:
    """Odmowa mówi, co się nie wpisze (zakup i VAT należny), dlaczego (art. 86 ust. 10e) i co zrobić. Nie podpowiada
    prawa `brak`: wtedy VAT wszedłby do kosztu, a to inna decyzja podatkowa."""
    if data_zaplaty is None:
        powod = f"Zakup nie ma daty zapłaty. {opcja_daty}"
        co = (
            "Program wpisze zakup, jeśli całość zapłacono w kwartale dnia obowiązku albo wcześniej. "
            "Gdy nie jest zapłacony albo zapłacono tylko część, rozlicz ten zakup poza programem."
        )
    else:
        powod = f"Data zapłaty {data_zaplaty.isoformat()} przypada w późniejszym kwartale niż dzień obowiązku."
        co = "Rozlicz ten zakup poza programem, w rozliczeniu za kwartał zapłaty."
    # Informacja VAT-UE bierze WNT z tego samego rejestru, więc odmowa zabiera nabycie także z niej.
    vat_ue = (
        f" Wykaż je też w informacji VAT-UE za {dzien.strftime('%Y-%m')}, bo z programu tam nie trafi, a ten obowiązek nie "
        "zależy od zapłaty (art. 100 ust. 1 pkt 2 ustawy o VAT)."
        if pola_naleznego == POLA_WNT
        else ""
    )
    kpir = (
        ""
        if pola_naleznego in (POLA_WNT, POLA_IMPORTU_TOWAROW)
        else " Ujmij też poza programem koszt w KPiR, a środek trwały przez ewidencję i odpisy, nie jako koszt."
    )
    return (
        f"Nie wpisuję tego zakupu z prawem do odliczenia VAT: podatnik jest na metodzie kasowej, a dzień obowiązku "
        f"to {dzien.isoformat()}. Według art. 86 ust. 10e ustawy o VAT prawo do odliczenia powstaje najwcześniej "
        f"w rozliczeniu za okres zapłaty, a program odlicza w okresie dnia obowiązku. {powod} {co} "
        f"Zakupu, którego nie wpiszesz, program nie ujmie wcale, także VAT należnego ({pola_naleznego}). Wtedy VAT należny "
        f"trzeba wykazać na czas poza programem, w rozliczeniu za okres obowiązku {dzien.strftime('%Y-%m')}, niezależnie "
        f"od zapłaty.{vat_ue}{kpir} Nic nie zapisano."
    )


#: Zakup zapisany z prawem `brak` ma cały VAT w koszcie, więc samo odliczenie poza programem liczyłoby go dwa razy.
_VAT_W_KOSZCIE = " Jeśli VAT z tego zakupu jest w koszcie w KPiR, po odliczeniu poza programem zdejmij go z kosztu."


def _komunikat_zmiany_prawa(dzien: date, data_zaplaty: date | None, opcja_daty: str, pola_naleznego: str) -> str:
    """Zakup jest już zapisany, więc jego VAT należny jest w rejestrze: odmowa nie każe wykazywać go drugi raz."""
    powod = (
        f"Nie zmieniam prawa do odliczenia: podatnik jest na metodzie kasowej, a dzień obowiązku to {dzien.isoformat()}. "
        "Według art. 86 ust. 10e ustawy o VAT prawo do odliczenia powstaje najwcześniej w rozliczeniu za okres zapłaty, "
        "a program odlicza w okresie dnia obowiązku. "
    )
    dotychczas = "Dotychczasowy wpis zostaje bez zmian, także VAT należny. "
    if data_zaplaty is None:
        return (
            powod
            + f"Zapłaty nie podano, więc nie wiadomo, czy przypada w kwartale dnia obowiązku albo wcześniej. "
            + f"{opcja_daty} "
            + dotychczas
            + "Nic nie zapisano."
        )
    koszt = "" if pola_naleznego in (POLA_WNT, POLA_IMPORTU_TOWAROW) else _VAT_W_KOSZCIE
    return (
        powod
        + f"Podana zapłata {data_zaplaty.isoformat()} przypada w późniejszym kwartale. "
        + dotychczas
        + f"Odliczenie rozlicz poza programem, w rozliczeniu za kwartał zapłaty.{koszt} Nic nie zapisano."
    )


def _komunikat_bez_wiersza(dzien: date, data_zaplaty: date | None, opcja_daty: str) -> str:
    """Import zapisany, gdy podatnik był nieczynny, nie ma wierszy rejestru, więc VAT należnego też tam nie ma.
    Bez daty odmowa mówi, jak ją podać, a z datą z późniejszego kwartału zakup rozlicza się poza programem."""
    okres = dzien.strftime("%Y-%m")
    if data_zaplaty is None:
        zdanie = (
            "Zapłaty nie podano, więc nie wiadomo, czy przypada w kwartale dnia obowiązku albo wcześniej. "
            f"{opcja_daty} Gdy przypada w późniejszym kwartale, należny wykaż na czas w rozliczeniu za {okres}, "
            "niezależnie od zapłaty, a odliczenie w rozliczeniu za kwartał zapłaty; oba poza programem. "
        )
    else:
        zdanie = (
            f"Podana zapłata {data_zaplaty.isoformat()} przypada w późniejszym kwartale. "
            f"Należny wykaż na czas w rozliczeniu za {okres}, niezależnie od zapłaty, a odliczenie w rozliczeniu "
            "za kwartał zapłaty; oba poza programem. "
        )
    return (
        f"Nie zapisuję prawa do odliczenia: podatnik jest na metodzie kasowej, dzień obowiązku to {dzien.isoformat()}. "
        "Według art. 86 ust. 10e ustawy o VAT prawo do odliczenia powstaje najwcześniej w rozliczeniu za okres zapłaty. "
        f"{zdanie}Tego zakupu nie ma w rejestrze VAT, więc bez zapisanego prawa JPK za {okres} z programu nie powstanie."
        f"{_VAT_W_KOSZCIE} Nic nie zapisano."
    )


def opcja_daty_zakupu_importu(*, art17: bool, zmiana: bool, polecenie_zmiany: str | None = None) -> str:
    """Zdanie o tym, gdzie podać datę zapłaty faktury spoza KSeF, gdy jej brak. Import usług i dostawę z art. 17
    zapisuje `kpir zaksieguj zakup-zagraniczny`. Przy zmianie prawa datę niesie `rejestr-vat import-uslug-odliczenie`
    z `--data-zaplaty`; `polecenie_zmiany` to to polecenie z numerem faktury i wybranym prawem, żeby odmowa dało się
    wykonać dosłownie."""
    if zmiana:
        polecenie = polecenie_zmiany or "rejestr-vat import-uslug-odliczenie --data-zaplaty RRRR-MM-DD"
        return f"Gdy zapłata jest już znana, podaj ją w poleceniu: {polecenie}, także w oknie i na stronie."
    polecenie = "kpir zaksieguj zakup-zagraniczny" + (" --towar-art17" if art17 else "")
    return (
        f"Gdy zakup jest już zapłacony, podaj datę zapłaty: --data-zaplaty RRRR-MM-DD w poleceniu {polecenie}, "
        "albo pole daty zapłaty w oknie i na stronie."
    )


def sprawdz_kasowy_zakup(
    conn: sqlite3.Connection,
    *,
    prawo: rv.PrawoDoOdliczenia | None,
    dzien_obowiazku: date,
    data_zaplaty: date | None,
    pola_naleznego: str,
    opcja_daty: str,
    zmiana_prawa: bool = False,
    w_rejestrze: bool = True,
) -> None:
    """Odmowa przed zapisem: zakup z prawem do odliczenia, którego VAT przypadłby przed zapłatą na metodzie kasowej.
    Ta sama reguła dla importu usług, dostawy z art. 17, WNT i importu towarów: zapis, zmiana prawa i ponowne
    zasilenie idą tędy. `w_rejestrze` False przy zmianie prawa: zakup nie ma jeszcze wierszy rejestru.
    Odmowa to `VatJpkError` z kodem `KOD_KASOWY`; nic jeszcze nie zapisano."""
    if kasowy_bez_zaplaty(conn, prawo=prawo, dzien_obowiazku=dzien_obowiazku, data_zaplaty=data_zaplaty):
        if zmiana_prawa and not w_rejestrze:
            raise VatJpkError(_komunikat_bez_wiersza(dzien_obowiazku, data_zaplaty, opcja_daty), kod=KOD_KASOWY)
        raise VatJpkError(
            _komunikat_zmiany_prawa(dzien_obowiazku, data_zaplaty, opcja_daty, pola_naleznego)
            if zmiana_prawa
            else _komunikat_kasowy(
                dzien=dzien_obowiazku,
                data_zaplaty=data_zaplaty,
                pola_naleznego=pola_naleznego,
                opcja_daty=opcja_daty,
            ),
            kod=KOD_KASOWY,
        )


def sprawdz_kasowy_zakup_faktury(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    prawo: rv.PrawoDoOdliczenia | None,
    zmiana_prawa: bool = False,
    data_zaplaty: date | None = None,
    polecenie_zmiany: str | None = None,
) -> None:
    """`sprawdz_kasowy_zakup` dla faktury już zapisanej: dzień obowiązku, zapłata, kraj dostawcy i flaga art. 17
    biorą się z jej wiersza. Woła ją zasilenie (import i art. 17) oraz zmiana prawa, zanim zapisze cokolwiek.
    `data_zaplaty` to zapłata, która ma się liczyć przy zmianie prawa, zanim trafi do wiersza (`None`: zapisana na fakturze).
    `polecenie_zmiany` to dosłowne polecenie, które odmowa podaje jako drogę dopisania daty."""
    if prawo is None or prawo == "brak":
        return
    f = conn.execute(
        "SELECT data_obowiazku, data_zaplaty, kraj_dostawcy, dostawca_nr_vat, art17_dostawa, usluga_zwolniona "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if f is None:
        raise NieprawidloweDaneError(
            f"Brak faktury zakupu id={faktura_zakupu_id}.", kod="rejestr_vat.zakup_poza_ksef"
        )
    # Faktura sprzed migracji 0144 nie ma dnia obowiązku, więc metody kasowej na ten dzień nie da się sprawdzić.
    # Zmiana jej prawa działa jak dotąd, a zasilenie i tak odmawia i każe dodać ją ponownie.
    if f[0] is None:
        return
    # Usługa zwolniona u usługodawcy (art. 17 ust. 1k) nie ma VAT z importu, więc reguła jej nie dotyczy.
    if f[5] == 1:
        return
    w_rejestrze = conn.execute(
        "SELECT 1 FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL",
        (faktura_zakupu_id,),
    ).fetchone() is not None
    if f[4] == 1:
        pola = "K_31/K_32"
    else:
        pola = "K_29/K_30" if _klasyfikuj_dostawce_importu(f[2], f[3]).z_ue else "K_27/K_28"
    zapisana = None if f[1] is None else date.fromisoformat(f[1])
    sprawdz_kasowy_zakup(
        conn,
        prawo=prawo,
        dzien_obowiazku=date.fromisoformat(f[0]),
        data_zaplaty=data_zaplaty if data_zaplaty is not None else zapisana,
        pola_naleznego=pola,
        opcja_daty=opcja_daty_zakupu_importu(
            art17=f[4] == 1, zmiana=zmiana_prawa, polecenie_zmiany=polecenie_zmiany
        ),
        zmiana_prawa=zmiana_prawa,
        w_rejestrze=w_rejestrze,
    )


_RZYMSKIE_KWARTALY = {1: "I", 2: "II", 3: "III", 4: "IV"}


def okres_rozliczeniowy(conn: sqlite3.Connection, dzien: date) -> tuple[str, str]:
    """Okres JPK, w którym wypada `dzien`: (klucz, etykieta). Przy JPK kwartalnym to kwartał, inaczej miesiąc, bo tak
    liczy go plik JPK (`jpk_kwartalny_na_dzien`). Porównanie okresów ma więc zgadzać się z plikiem, a nie z miesiącem."""
    if podatki_profil.jpk_kwartalny_na_dzien(conn, dzien) is True:
        kwartal = (dzien.month - 1) // 3 + 1
        return f"{dzien.year}-K{kwartal}", f"{_RZYMSKIE_KWARTALY[kwartal]} kwartał {dzien.year}"
    miesiac = dzien.strftime("%Y-%m")
    return miesiac, miesiac


def sprawdz_zmiane_zaplaty(conn: sqlite3.Connection, *, faktura_zakupu_id: int, data_zaplaty: date) -> None:
    """Data zapłaty dopisana albo zmieniona po zapisie faktury (zmiana prawa do odliczenia importu usług). Jak przy WNT
    nowa data zastępuje zapisaną, a stara zostaje w dzienniku (`_ustaw_zaplate`). Odmowa pada tylko wtedy, gdy data
    przesuwa dzień obowiązku: wtedy okres VAT i kurs wiersza rejestru zmieniłyby się, a program po zapisie ich nie przelicza."""
    f = conn.execute(
        "SELECT data_wykonania, data_wystawienia, data_obowiazku FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if f is None:
        raise NieprawidloweDaneError(f"Brak faktury zakupu id={faktura_zakupu_id}.", kod="rejestr_vat.zakup_poza_ksef")
    if f[0] is None or f[1] is None or f[2] is None:
        raise NieprawidloweDaneError(
            f"Faktura zakupu id={faktura_zakupu_id} nie ma dnia obowiązku, więc data zapłaty nie ma do czego się "
            "odnieść. Dodaj fakturę ponownie. Nic nie zapisano.",
            kod="rejestr_vat.import_uslug_odliczenie",
        )
    obowiazek = date.fromisoformat(f[2])
    nowy = dzien_obowiazku(f[0], f[1], data_zaplaty.isoformat())
    if nowy == obowiazek:
        return
    klucz_stary, etykieta_stary = okres_rozliczeniowy(conn, obowiazek)
    klucz_nowy, etykieta_nowy = okres_rozliczeniowy(conn, nowy)
    przypadek, forma_dnia = ("przed", "dniem") if nowy < obowiazek else ("po", "dniu")
    poczatek = (
        f"Zapłata {data_zaplaty.isoformat()} przypada {przypadek} {forma_dnia} obowiązku {obowiazek.isoformat()}, "
        f"więc dzień obowiązku przesunąłby się na {nowy.isoformat()}. "
    )
    if klucz_stary == klucz_nowy:
        # Ten sam okres VAT: zmienia się co najwyżej kurs z dnia obowiązku, a wiersz nie trafia do innego okresu.
        dalej = (
            f"Okres VAT się nie zmienia ({etykieta_stary}), więc VAT nie trzeba wykazywać ponownie. "
            "Kurs VAT z nowego dnia obowiązku może być jednak inny, a program po zapisie go nie przelicza. "
        )
    else:
        dalej = (
            f"Okres VAT się zmienia: JPK za {etykieta_stary} nadal zawiera ten wiersz, więc trzeba go w pliku poprawić "
            f"poza programem, a VAT należny wykazać za {etykieta_nowy}. "
        )
    raise NieprawidloweDaneError(
        poczatek + dalej + "Program wiersza nie przenosi, więc nic nie zapisano.",
        kod="rejestr_vat.import_uslug_odliczenie",
    )


def _ustaw_zaplate(conn: sqlite3.Connection, *, faktura_zakupu_id: int, zapisana: str | None, data_zaplaty: date) -> None:
    """Zapisuje datę zapłaty na fakturze po sprawdzeniu `sprawdz_zmiane_zaplaty` i wpisuje to do dziennika."""
    conn.execute(
        "UPDATE faktura_zakupu SET data_zaplaty = ? WHERE id = ?", (data_zaplaty.isoformat(), faktura_zakupu_id)
    )
    dziennik.zapisz(
        conn,
        operacja="faktura_zakupu_zaplata_ustawiona",
        encja="faktura_zakupu",
        encja_id=faktura_zakupu_id,
        dane_przed={"data_zaplaty": zapisana},
        dane_po={"data_zaplaty": data_zaplaty.isoformat()},
    )


def _vat_do_odliczenia_lub_zero(
    prawo: rv.PrawoDoOdliczenia | None, proporcja: Decimal | None, podatek: Decimal
) -> Decimal:
    vat = _vat_do_odliczenia(prawo, proporcja, podatek)
    return Decimal("0") if vat is None else vat


def zwieksza_odliczenie_importu(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    prawo: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None,
) -> bool:
    """Czy zmiana prawa do odliczenia importu usług zwiększa VAT do odliczenia względem zapisanego. Tylko wtedy liczy się
    reguła metody kasowej: zmiana w dół nic nie odlicza przed zapłatą. Stary VAT to kwota, która już stoi w wierszu zakupu:
    K_41 dla środka trwałego, K_43 dla pozostałych. Nie liczy się go z prawa na fakturze, bo faktura sprzed migracji 0216
    prawa nie ma, a wiersz je niesie. Brak prawa i `brak` to zero. Bez wiersza rejestru to pierwszy wpis, więc odpowiedź
    brzmi tak (pełna reguła)."""
    f = conn.execute(
        "SELECT kraj_dostawcy, dostawca_nr_vat FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    sprzedaz = conn.execute(
        "SELECT k_27, k_28, k_29, k_30 FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL",
        (faktura_zakupu_id,),
    ).fetchone()
    zakup = conn.execute(
        "SELECT srodek_trwaly, k_41, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if f is None or sprzedaz is None or zakup is None:
        return True
    k_podatek = sprzedaz[3] if _klasyfikuj_dostawce_importu(f[0], f[1]).z_ue else sprzedaz[1]
    if k_podatek is None:
        return True
    podatek = Decimal(k_podatek)
    srodek, k_41, k_43 = zakup
    zapisany_vat = k_41 if srodek else k_43
    stary = Decimal(0) if zapisany_vat is None else Decimal(zapisany_vat)
    return _vat_do_odliczenia_lub_zero(prawo, proporcja, podatek) > stary


def zapisz_fakture(
    conn: sqlite3.Connection, zakup: ZakupPozaKSeF, *, nabywca_nip: str | None
) -> int:
    """Zapisuje fakturę spoza KSeF jako wiersz `faktura_zakupu`
    (`zrodlo = 'poza_ksef'`, niezaksięgowana). Druga ta sama faktura tego
    usługodawcy to odmowa, nie duplikat."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        istnieje = conn.execute(
            "SELECT id FROM faktura_zakupu WHERE nr_ksef = ?",
            (zakup.nr_ksef_techniczny,),
        ).fetchone()
        if istnieje is not None:
            raise NieprawidloweDaneError(
                f"Faktura {zakup.numer_faktury} usługodawcy {zakup.dostawca.nr_vat} jest już w "
                f"programie (faktura zakupu id={istnieje['id']}). Drugi raz jej nie dodaję.", kod="rejestr_vat.zakup_poza_ksef"
            )
        wystawiona = zakup.data_wystawienia.isoformat()
        cur = conn.execute(
            """
            INSERT INTO faktura_zakupu (
                nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
                data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
                data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
                zrodlo, kraj_dostawcy, dostawca_nr_vat, kurs_nbp, tabela_nbp,
                data_zaplaty, netto_pln, vat_obcy_pln, vat_obcy_do_kosztow,
                podatek_import_pln, data_wykonania, data_obowiazku, kurs_vat,
                tabela_vat, netto_vat_pln, usluga_zwolniona,
                prawo_do_odliczenia_importu, proporcja_odliczenia_importu, sprzedawca_adres
            ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '',
                      'poza_ksef', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                zakup.nr_ksef_techniczny,
                zakup.numer_faktury,
                zakup.nazwa_dostawcy,
                nabywca_nip,
                wystawiona,
                wystawiona,
                wystawiona,
                wystawiona,
                str(zakup.netto),
                str(zakup.vat_obcy),
                str(zakup.brutto),
                zakup.waluta,
                zakup.dostawca.kraj,
                zakup.dostawca.nr_vat,
                str(zakup.kurs) if zakup.kurs is not None else None,
                zakup.tabela_nbp,
                None if zakup.data_zaplaty is None else zakup.data_zaplaty.isoformat(),
                str(zakup.netto_pln),
                str(zakup.vat_obcy_pln),
                None if zakup.vat_obcy_do_kosztow is None else int(zakup.vat_obcy_do_kosztow),
                None if zakup.podatek_import_pln is None else str(zakup.podatek_import_pln),
                zakup.data_wykonania.isoformat(),
                zakup.data_obowiazku.isoformat(),
                str(zakup.kurs_vat) if zakup.kurs_vat is not None else None,
                zakup.tabela_vat,
                None if zakup.netto_vat_pln is None else str(zakup.netto_vat_pln),
                None if zakup.usluga_zwolniona is None else int(zakup.usluga_zwolniona),
                zakup.prawo_do_odliczenia,
                None if zakup.proporcja_odliczenia is None else str(zakup.proporcja_odliczenia),
                zakup.adres_dostawcy,
            ),
        )
        return wymagany_lastrowid(cur)


def zasilanie_import_uslug(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    srodek_trwaly: bool = False,
    podstawa_czesciowego: rv.PodstawaCzesciowego | None = None,
    udzial_pojazdu: Decimal | None = None,
) -> tuple[int | None, int | None]:
    """Wpisuje import usług z faktury `poza_ksef` po obu stronach rejestru VAT
    jednym zapisem: `rejestr_vat_import_uslug` (K_27/K_28 albo K_29/K_30) i
    `rejestr_vat_zakup` (K_42/K_43 według prawa do odliczenia zapisanego na fakturze).
    Zwraca `(id wiersza sprzedaży, id wiersza zakupu)`.

    Okres to miesiąc dnia obowiązku podatkowego, a kurs VAT to kurs z dnia przed
    nim. Przy usłudze zwolnionej u usługodawcy (art. 17 ust. 1k) importu nie ma:
    zwraca `(None, None)`. Polski VAT sprzedawcy nie trafia nigdzie do rejestru."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        f = conn.execute(
            "SELECT * FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if f is None:
            raise NieprawidloweDaneError(f"Brak faktury zakupu id={faktura_zakupu_id}.", kod="rejestr_vat.zakup_poza_ksef")
        if f["zrodlo"] != "poza_ksef":
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} pochodzi z KSeF — import usług dotyczy "
                "tylko faktur dodanych spoza KSeF.", kod="rejestr_vat.zakup_poza_ksef"
            )
        if f["usluga_zwolniona"] == 1:
            return None, None
        if f["data_obowiazku"] is None or f["netto_vat_pln"] is None or f["podatek_import_pln"] is None:
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} nie ma dnia obowiązku albo kwot VAT importu "
                "(dodana przed zmianą importu usług). Dodaj ją ponownie.", kod="rejestr_vat.zakup_poza_ksef"
            )
        dostawca = _klasyfikuj_dostawce_importu(f["kraj_dostawcy"], f["dostawca_nr_vat"])
        okres = f["data_obowiazku"][:7]
        podstawa = str(_zaokr(Decimal(f["netto_vat_pln"])))
        podatek = str(_zaokr(Decimal(f["podatek_import_pln"])))
        prawo = f["prawo_do_odliczenia_importu"]
        if prawo is None:
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} nie ma prawa do odliczenia VAT z importu. Wybierz je: "
                "rejestr-vat import-uslug-odliczenie.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
        # Zapis K_42/K_43 idzie tu w każdej drodze (zapis faktury i zmiana prawa), więc reguła stoi przed nim.
        # Nota korygująca idzie za fakturą pierwotną, więc reguła kasowa (zapłata w częściach) jej nie dotyczy.
        if f["koryguje_faktura_zakupu_id"] is None:
            sprawdz_kasowy_zakup_faktury(conn, faktura_zakupu_id=faktura_zakupu_id, prawo=prawo)
        proporcja = None if f["proporcja_odliczenia_importu"] is None else Decimal(f["proporcja_odliczenia_importu"])
        rv.waliduj_podstawe(prawo, podstawa_czesciowego)
        vat_do_odliczenia = _vat_do_odliczenia(prawo, proporcja, Decimal(podatek))
        k_podstawa, k_podatek = ("k_29", "k_30") if dostawca.z_ue else ("k_27", "k_28")

        # DataSprzedazy w JPK to data wykonania usługi albo otrzymania zapłaty, gdy jest inna niż wystawienie.
        # Dzień obowiązku to właśnie ta z tych dat, która wypada wcześniej (art. 19a ust. 1 i 8).
        cur_sprzedaz = conn.execute(
            f"""
            INSERT INTO rejestr_vat_import_uslug (
                okres, faktura_zakupu_id, kod_kraju_tin, nr_kontrahenta,
                nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, data_sprzedazy,
                kurs_vat, tabela_vat, {k_podstawa}, {k_podatek}
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres,
                faktura_zakupu_id,
                dostawca.kod_kraju_tin,
                dostawca.nr_bez_kodu,
                f["sprzedawca_nazwa"],
                f["numer_faktury"],
                f["data_wystawienia"],
                f["data_obowiazku"],
                f["kurs_vat"],
                f["tabela_vat"],
                podstawa,
                podatek,
            ),
        )
        # Ta sama reguła co KSeF: środek trwały idzie do K_40/K_41, zwykły zakup do K_42/K_43.
        # Kolumny kwot zależą od prawa: przy 'brak' nic nie wchodzi do K_42/K_43 (jak w `model.zasilanie_zakup`).
        kol_netto, kol_vat = ("k_40", "k_41") if srodek_trwaly else ("k_42", "k_43")
        cur_zakup = conn.execute(
            f"""
            INSERT INTO rejestr_vat_zakup (
                okres, faktura_zakupu_id, nr_dostawcy, kod_kraju_tin, nazwa_dostawcy,
                dowod_zakupu, data_zakupu, nr_ksef, off, bfk, imp,
                prawo_do_odliczenia, proporcja_odliczenia, podstawa_czesciowego, srodek_trwaly, kurs_vat,
                tabela_vat, {kol_netto}, {kol_vat}, udzial_pojazdu
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, 1, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres,
                faktura_zakupu_id,
                dostawca.nr_bez_kodu,
                dostawca.kod_kraju_tin,
                f["sprzedawca_nazwa"],
                f["numer_faktury"],
                f["data_wystawienia"],
                prawo,
                None if proporcja is None else str(proporcja),
                podstawa_czesciowego,
                1 if srodek_trwaly else 0,
                f["kurs_vat"],
                f["tabela_vat"],
                None if prawo == "brak" else podstawa,
                None if vat_do_odliczenia is None else str(vat_do_odliczenia),
                None if udzial_pojazdu is None else str(udzial_pojazdu),
            ),
        )
        rejestr_import_id = wymagany_lastrowid(cur_sprzedaz)
        rejestr_zakup_id = wymagany_lastrowid(cur_zakup)
        dziennik.zapisz(
            conn,
            operacja="rejestr_vat_import_uslug_zasilony",
            encja="faktura_zakupu",
            encja_id=faktura_zakupu_id,
            dane_po={
                "okres": okres,
                "rejestr_import_id": rejestr_import_id,
                "rejestr_zakup_id": rejestr_zakup_id,
                "podstawa": podstawa,
                "podatek": podatek,
                "prawo_do_odliczenia": prawo,
                "srodek_trwaly": srodek_trwaly,
            },
        )
        return rejestr_import_id, rejestr_zakup_id


#: Kolumny wiersza zakupu, które zmienia zmiana prawa do odliczenia importu; trafiają do dziennika przed i po.
_KOLUMNY_DZIENNIKA_ZAKUPU: tuple[str, ...] = (
    "prawo_do_odliczenia",
    "proporcja_odliczenia",
    "podstawa_czesciowego",
    "udzial_pojazdu",
    "k_40",
    "k_41",
    "k_42",
    "k_43",
)


def _stan_zakupu_importu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, srodek_trwaly, " + ", ".join(_KOLUMNY_DZIENNIKA_ZAKUPU) + " FROM rejestr_vat_zakup "
        "WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()


def _srodek_zaksiegowany(conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool:
    """Czy faktura weszła do KPiR jako środek trwały: flaga z dziennika księgowania. Wiersz rejestru jeszcze
    nie istnieje, gdy import zapisano przy nieczynnym podatniku, więc flagi nie ma skd wziąć inaczej."""
    wiersz = conn.execute(
        "SELECT json_extract(dane_po, '$.srodek_trwaly') FROM dziennik_zdarzen "
        "WHERE operacja = 'ksiegowanie_faktury_zakupu' AND encja = 'kpir_wpis' "
        "AND json_extract(dane_po, '$.faktura_zakupu_id') = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Brak zapisu księgowania faktury zakupu id={faktura_zakupu_id}, więc nie wiadomo, czy to środek trwały.",
            kod="rejestr_vat.import_uslug_odliczenie",
        )
    return bool(wiersz[0])


def ustaw_odliczenie(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None,
    podstawa_czesciowego: rv.PodstawaCzesciowego | None,
    udzial_pojazdu: Decimal | None = None,
    data_zaplaty: date | None = None,
    polecenie_zmiany: str | None = None,
) -> None:
    """Prawo do odliczenia z importu usług dla faktury zapisanej bez niego (sprzed migracji 0216)
    albo jego zmiana. Zmienia wiersz zakupu, a K_42/K_43 (albo K_40/K_41 dla środka) idą za nim.
    Podatek należny (K_27-K_30) się nie zmienia. `data_zaplaty` (jeśli podana) zapisuje się na fakturze przed
    kontrolą kasową, która czyta ją z wiersza; `polecenie_zmiany` idzie do odmowy.

    Podstawa i podatek idą z wiersza sprzedaży importu, czyli z kwot, które JPK już wykazał.
    Faktura sprzed migracji 0144 nie ma `netto_vat_pln`, więc z samej faktury nie da się policzyć
    K_42/K_43 tak, by równały się K_27/K_28 albo K_29/K_30."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        f = conn.execute(
            "SELECT zrodlo, usluga_zwolniona, kraj_dostawcy, dostawca_nr_vat, podatek_import_pln, "
            "prawo_do_odliczenia_importu, data_zaplaty FROM faktura_zakupu WHERE id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        if f is None:
            raise NieprawidloweDaneError(f"Brak faktury zakupu id={faktura_zakupu_id}.", kod="rejestr_vat.zakup_poza_ksef")
        if f["zrodlo"] != "poza_ksef" or f["usluga_zwolniona"] == 1 or f["podatek_import_pln"] is None:
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} nie ma importu VAT do odliczenia (nie jest spoza KSeF "
                "albo usługa jest zwolniona u usługodawcy).",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
        _sprawdz_odliczenie(prawo_do_odliczenia, proporcja, ma_vat=True)
        rv.waliduj_podstawe(prawo_do_odliczenia, podstawa_czesciowego)
        if data_zaplaty is not None and f["data_zaplaty"] != data_zaplaty.isoformat():
            sprawdz_zmiane_zaplaty(conn, faktura_zakupu_id=faktura_zakupu_id, data_zaplaty=data_zaplaty)
            _ustaw_zaplate(
                conn, faktura_zakupu_id=faktura_zakupu_id, zapisana=f["data_zaplaty"], data_zaplaty=data_zaplaty
            )
        zakup = _stan_zakupu_importu(conn, faktura_zakupu_id)
        if zakup is None:
            sprawdz_kasowy_zakup_faktury(
                conn,
                faktura_zakupu_id=faktura_zakupu_id,
                prawo=prawo_do_odliczenia,
                zmiana_prawa=True,
                polecenie_zmiany=polecenie_zmiany,
            )
            # Import zapisany, gdy podatnik był nieczynny, nie ma wierszy rejestru. Skoro status na dzień obowiązku jest
            # już czynny, wiersze powstają tym samym zasileniem co przy zapisie. Prawo idzie na fakturę przed zasileniem,
            # bo zasilanie czyta je z faktury.
            conn.execute(
                "UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = ?, proporcja_odliczenia_importu = ? WHERE id = ?",
                (prawo_do_odliczenia, None if proporcja is None else str(proporcja), faktura_zakupu_id),
            )
            zasilanie_import_uslug(
                conn,
                faktura_zakupu_id,
                srodek_trwaly=_srodek_zaksiegowany(conn, faktura_zakupu_id),
                podstawa_czesciowego=podstawa_czesciowego,
                udzial_pojazdu=udzial_pojazdu,
            )
            return
        przed = {
            **{k: zakup[k] for k in _KOLUMNY_DZIENNIKA_ZAKUPU},
            "prawo_do_odliczenia_importu": f["prawo_do_odliczenia_importu"],
        }
        z_ue = _klasyfikuj_dostawce_importu(f["kraj_dostawcy"], f["dostawca_nr_vat"]).z_ue
        k_podstawa, k_podatek = ("k_29", "k_30") if z_ue else ("k_27", "k_28")
        sprzedaz = conn.execute(
            "SELECT k_27, k_28, k_29, k_30 FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL",
            (faktura_zakupu_id,),
        ).fetchone()
        if sprzedaz is None or sprzedaz[k_podstawa] is None or sprzedaz[k_podatek] is None:
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} nie ma wiersza importu usług w rejestrze VAT.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
        podatek = Decimal(sprzedaz[k_podatek])
        vat_do_odliczenia = _vat_do_odliczenia(prawo_do_odliczenia, proporcja, podatek)
        podstawa = Decimal(sprzedaz[k_podstawa])
        if zwieksza_odliczenie_importu(
            conn, faktura_zakupu_id=faktura_zakupu_id, prawo=prawo_do_odliczenia, proporcja=proporcja
        ):
            sprawdz_kasowy_zakup_faktury(
                conn,
                faktura_zakupu_id=faktura_zakupu_id,
                prawo=prawo_do_odliczenia,
                zmiana_prawa=True,
                polecenie_zmiany=polecenie_zmiany,
            )
        kol_netto, kol_vat = ("k_40", "k_41") if zakup["srodek_trwaly"] else ("k_42", "k_43")
        conn.execute(
            "UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = ?, proporcja_odliczenia_importu = ? WHERE id = ?",
            (prawo_do_odliczenia, None if proporcja is None else str(proporcja), faktura_zakupu_id),
        )
        conn.execute(
            f"UPDATE rejestr_vat_zakup SET prawo_do_odliczenia = ?, proporcja_odliczenia = ?, "
            f"podstawa_czesciowego = ?, udzial_pojazdu = ?, {kol_netto} = ?, {kol_vat} = ? WHERE faktura_zakupu_id = ?",
            (
                prawo_do_odliczenia,
                None if proporcja is None else str(proporcja),
                podstawa_czesciowego,
                None if udzial_pojazdu is None else str(udzial_pojazdu),
                None if prawo_do_odliczenia == "brak" else str(podstawa),
                None if vat_do_odliczenia is None else str(vat_do_odliczenia),
                faktura_zakupu_id,
            ),
        )
        po = _stan_zakupu_importu(conn, faktura_zakupu_id)
        assert po is not None  # wiersz zmieniony wyżej w tej samej transakcji
        dziennik.zapisz(
            conn,
            operacja="rejestr_vat_import_uslug_odliczenie",
            encja="rejestr_vat_zakup",
            encja_id=zakup["id"],
            dane_przed=przed,
            dane_po={
                **{k: po[k] for k in _KOLUMNY_DZIENNIKA_ZAKUPU},
                "prawo_do_odliczenia_importu": prawo_do_odliczenia,
            },
        )
