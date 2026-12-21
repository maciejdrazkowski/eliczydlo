"""Rejestr VAT sprzedaży i zakupu.

`rejestr_vat` jest CZYSTYM KONSUMENTEM: czyta
`faktura_sprzedazy`/`pozycja_faktury_sprzedazy` i
`faktura_zakupu`, zapisuje wyłącznie do WŁASNYCH tabel
(`rejestr_vat_sprzedaz`, `rejestr_vat_zakup`, migracja 0005). Nigdy nie
pisze do `kpir_wpis` — kierunek zależności.

Klasyfikacje, których program NIE wyprowadza automatycznie z treści
faktury (GTU, TP, prawo do odliczenia) są DECYZJĄ KSIĘGOWĄ przekazywaną
jawnie przez wołającego — dokładnie ten sam wzorzec co `zalacznik_15`
i `kolumna_kosztu` (`kpir.model`)."""

from __future__ import annotations

from eliczydlo.bledy import VatJpkError
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import przelicz_na_pln
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.kpir.model import NAZWA_SPRZEDAWCY_TESTOWEGO
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import vat_kasowy
from eliczydlo.podatki.momenty import data_obowiazku_vat, dzien_w_polsce, okres_miesieczny
from eliczydlo.terminarz.swieta import ostatni_dzien_roboczy_przed

DokumentZakupu = Literal["MK", "VAT_RR", "WEW"]
PrawoDoOdliczenia = Literal["pelne", "czesciowe", "brak"]

_GROSZ = Decimal("0.01")

#: Mapowanie kodu stawki VAT (jak w `faktury.model.STAWKI_DOPUSZCZONE`) na
#: parę kolumn (K_podstawa, K_podatek) rejestru sprzedaży — wprost wg
#: `SprzedazWiersz` w `JPK_V7M(3)_schemat.xsd`. Stawka "0" i "zw" mają
#: tylko kolumnę podstawy (podatek zawsze 0, schema nie przewiduje dla
#: nich osobnego pola podatku).
#: Stawki zagraniczne (migracja 0065): "np II" (usługi z art. 100 ust. 1 pkt 4)
#: wpisuje się w K_11 i w K_12 jednocześnie. Że K_12 jest pozycją „w tym” względem
#: K_11, to wniosek z sumy P_37 (XSD nie mówi tego wprost), do potwierdzenia
#: objaśnieniami MF do JPK_V7M(3).
_KOLUMNY_STAWKI: dict[str, tuple[tuple[str, ...], str | None]] = {
    "23": (("k_19",), "k_20"),
    "8": (("k_17",), "k_18"),
    "5": (("k_15",), "k_16"),
    "0": (("k_13",), None),
    "zw": (("k_10",), None),
    "0 WDT": (("k_21",), None),
    "0 EX": (("k_22",), None),
    "np I": (("k_11",), None),
    "np II": (("k_11", "k_12"), None),
}

# Kody GTU z ust. 3 rozporządzenia MF z 15.10.2019 (JPK_V7M, pola
#: GTU_01–GTU_13) ze skróconym opisem dla kreatora faktury.
OPISY_GTU: dict[str, str] = {
    "01": "napoje alkoholowe",
    "02": "paliwa (art. 103 ust. 5aa)",
    "03": "oleje opałowe i smarowe",
    "04": "wyroby tytoniowe, susz, płyn do e-papierosów",
    "05": "odpady",
    "06": "urządzenia elektroniczne, części i materiały",
    "07": "pojazdy i części samochodowe",
    "08": "metale szlachetne i nieszlachetne",
    "09": "leki i wyroby medyczne",
    "10": "dostawa budynków, budowli i gruntów",
    "11": "przenoszenie uprawnień do emisji gazów cieplarnianych",
    "12": "usługi niematerialne: doradcze, prawne, zarządcze, marketingowe i podobne",
    "13": "usługi transportowe i gospodarki magazynowej",
}
KODY_GTU = tuple(OPISY_GTU)

_GTU_POLA = tuple(f"gtu_{kod}" for kod in KODY_GTU)


def kody_gtu(kody: str | Iterable[str]) -> frozenset[str]:
    """Kody GTU z napisu `"01,12"` albo z listy napisów -> `frozenset`
    dwucyfrowych kodów (`"1"` -> `"01"`). Nieznany kod to `ValueError`.

    Wołający sprawdza kody PRZED wystawieniem faktury: `zasilanie_sprzedaz`
    biegnie dopiero po wysyłce do KSeF, więc odmowa tam zostawiłaby fakturę
    w rejestrze krajowym bez wiersza w rejestrze VAT."""
    czesci = kody.split(",") if isinstance(kody, str) else kody
    wynik = frozenset(c.strip().zfill(2) for c in czesci if c.strip())
    nieznane = sorted(wynik - set(KODY_GTU))
    if nieznane:
        raise ValueError(
            f"Nieznane kody GTU: {', '.join(nieznane)} — dopuszczone: {', '.join(KODY_GTU)}."
        )
    return wynik


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def zasilanie_sprzedaz(
    conn: sqlite3.Connection,
    faktura_sprzedazy_id: int,
    *,
    gtu: frozenset[str] = frozenset(),
    tp: bool = False,
) -> int:
    """Zasila `rejestr_vat_sprzedaz` z jednej faktury sprzedaży.

    Faktura do paragonu (`faktura_do_paragonu`) idzie jako TypDokumentu FP: sprzedaż
    jest już w raporcie kasy (RO), więc `jpk` nie dolicza jej do sum deklaracji. Nabywca
    bez NIP (`brak_id`) ma w JPK numer kontrahenta BRAK.

    Rozbicie kwot per stawkę VAT liczone z `pozycja_faktury_sprzedazy`
    (nie z samego zagregowanego `netto`/`vat` faktury — faktura
    wielostawkowa musi trafić do właściwych kolumn K_xx osobno).

    `gtu`: zbiór kodów GTU faktycznie dotyczących tej faktury (np.
    `frozenset({"10"})` przy sprzedaży gruntu/budynku — usługa budowlana
    jako USŁUGA zwykle nie ma żadnego GTU, GTU_10 dotyczy DOSTAWY
    budynków/budowli/gruntów, nie usługi budowlanej, patrz README modułu).

    Idempotentne: ponowne wywołanie dla tej samej faktury zwraca id już
    istniejącego wiersza, nie tworzy duplikatu (UNIQUE na
    faktura_sprzedazy_id — analogicznie do idempotencji `ksef pull`).

    Sprawdzenie idempotencji, odczyt faktury z pozycjami i zapis wiersza
    są w JEDNEJ transakcji. Sprawdzenie przed `BEGIN IMMEDIATE` niczego
    nie gwarantowało: dwóch równoległych pisarzy mogło je przejść
    jednocześnie i o duplikat rozbiłby się dopiero UNIQUE."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        istniejacy = conn.execute(
            "SELECT id FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
            (faktura_sprzedazy_id,),
        ).fetchone()
        if istniejacy is not None:
            return istniejacy["id"]

        faktura = conn.execute(
            "SELECT * FROM faktura_sprzedazy WHERE id = ?", (faktura_sprzedazy_id,)
        ).fetchone()
        if faktura is None:
            raise VatJpkError(f"Brak faktury sprzedaży id={faktura_sprzedazy_id}", kod="rejestr_vat.faktura_nieznana")
        if faktura["status"] not in ("przyjeta", "wyslana", "offline"):
            raise VatJpkError(
                f"Faktura {faktura['numer']} ma status {faktura['status']!r} — "
                "rejestr VAT przyjmuje tylko faktury faktycznie wystawione "
                "(przyjeta/wyslana/offline), nie robocze ani odrzucone.", kod="rejestr_vat.faktura_nieprzyjeta"
            )

        pozycje = conn.execute(
            "SELECT stawka_vat, wartosc_netto, kwota_vat, stan_przed "
            "FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? ORDER BY lp",
            (faktura_sprzedazy_id,),
        ).fetchall()

        # Rodzaj dokumentu, który niesie kwoty: dla korekty (seria FK) rodzaj korygowanej faktury.
        rodzaj = faktura["seria"]
        if rodzaj == "FK":
            rodzaj = conn.execute(
                "SELECT seria FROM faktura_sprzedazy WHERE id = ?",
                (faktura["koryguje_fakture_id"],),
            ).fetchone()[0]
        sumy: dict[str, tuple[Decimal, Decimal]] = {}
        if rodzaj in ("ZAL", "ROZ"):
            # Faktury zaliczkowe i rozliczeniowe, także ich korekty KOR_ZAL i KOR_ROZ, niosą kwoty
            # policzone w `faktury.model`: zaliczkę wzorem z art. 106f ust. 1 pkt 3, rozliczenie
            # proporcją z art. 106f ust. 3 (przykład 14 broszury FA(3)). Biorę je z dokumentu
            # odtworzonego z XML, czyli te same liczby co P_13_x/P_14_x, więc rejestr i dokument
            # nie mogą się rozjechać. Korekta niesie RÓŻNICĘ, którą liczy `faktury.model`.
            sumy = dict(
                faktury_odtworz.odtworz_z_bazy(conn, faktura_sprzedazy_id).sumy_per_stawka()
            )
        else:
            # Faktura korygująca (seria FK, migracja 0041) ma wiersze „przed" i
            # „po" — do rejestru idzie RÓŻNICA, czyli wiersz `stan_przed` ze
            # znakiem minus. Tak samo liczy P_13_x/P_14_x w XML
            # (`faktury.model.podsumuj_pozycje`), więc rejestr i dokument w KSeF
            # nie mogą się rozjechać. Faktura podstawowa nie ma takich wierszy.
            for p in pozycje:
                znak = Decimal("-1") if p["stan_przed"] else Decimal("1")
                netto, vat = sumy.get(p["stawka_vat"], (Decimal("0"), Decimal("0")))
                sumy[p["stawka_vat"]] = (
                    netto + znak * _dec(p["wartosc_netto"]),
                    vat + znak * _dec(p["kwota_vat"]),
                )

        # Faktura w walucie obcej: podstawa i VAT w złotych po kursie VAT z faktury,
        # tym samym wzorem co `faktury.model.DaneFaktury.netto_pln_per_stawka` i
        # `vat_pln_per_stawka` (art. 106e ust. 11 ustawy o VAT).
        kurs = None if faktura["kurs_nbp"] is None else _dec(faktura["kurs_nbp"])
        wartosci_kolumn_dec: dict[str, Decimal] = {}
        for stawka, (netto, vat) in sumy.items():
            kol_podstawy, kol_podatek = _KOLUMNY_STAWKI[stawka]
            podstawa = _zaokr(netto) if kurs is None else przelicz_na_pln(netto, kurs)
            for kol_podstawa in kol_podstawy:
                wartosci_kolumn_dec[kol_podstawa] = (
                    wartosci_kolumn_dec.get(kol_podstawa, Decimal("0")) + podstawa
                )
            if kol_podatek is not None:
                wartosci_kolumn_dec[kol_podatek] = (
                    _zaokr(vat) if kurs is None else przelicz_na_pln(vat, kurs)
                )
        wartosci_kolumn: dict[str, str] = {
            kol: str(wartosc) for kol, wartosc in wartosci_kolumn_dec.items()
        }

        # Okres deklaracji wyznacza MOMENT POWSTANIA OBOWIĄZKU
        # PODATKOWEGO, a ten przy usługach budowlanych na rzecz
        # podatnika zależy od daty wystawienia, nie od daty sprzedaży
        # (art. 19a ust. 5 pkt 3 lit. a ustawy o VAT). Do brany
        # był zawsze dzień sprzedaży — przy przełomie miesiąca faktura
        # trafiała do JPK_V7M o miesiąc za wcześnie.
        if faktura["data_wystawienia"] is None:
            raise VatJpkError(
                f"Faktura {faktura['numer']} (id={faktura_sprzedazy_id}) nie ma "
                "daty wystawienia, a z niej liczy się okres obowiązku "
                "podatkowego. Uzupełnij datę wystawienia, potem powtórz "
                "zasilenie rejestru VAT.", kod="rejestr_vat.bez_daty_wystawienia"
            )

        data_wykonania = date.fromisoformat(
            faktura["data_sprzedazy"] or faktura["data_wystawienia"]
        )
        data_wystawienia = date.fromisoformat(faktura["data_wystawienia"])
        # WDT (stawka 0 WDT) ma obowiązek z art. 20 ust. 1: okres to miesiąc wystawienia
        # albo 15. dzień następnego miesiąca, a nie miesiąc dostawy.
        wdt = any(p["stawka_vat"] == "0 WDT" for p in pozycje)
        kasowa = podatki_profil.metoda_kasowa_w_dniach(conn, [data_wykonania]) is True
        nabywca_czynny: int | None = None
        if kasowa:
            # Metoda kasowa: obowiązek idzie z zapłat (`podatki.vat_kasowy`), a wiersz niesie kwoty
            # całej faktury i okres wykonania, do którego liczy się limit małego podatnika.
            if rodzaj in ("FK", "ZAL", "ROZ") or faktura["seria"] in ("FK", "ZAL", "ROZ"):
                raise VatJpkError(
                    f"Faktura {faktura['numer']} jest na metodzie kasowej, a jej seria {faktura['seria']} "
                    "nie ma jeszcze rozliczenia kasowego. Rejestr VAT jej nie przyjmuje.",
                    kod="rejestr_vat.kasowa_seria",
                )
            if faktura["nabywca_rodzaj_id"] == "brak_id":
                nabywca_czynny = 0
            else:
                czynny = vat_kasowy.czynny_nabywca_z_wykazu(conn, faktura["nabywca_nip"])
                if czynny is None:
                    raise VatJpkError(
                        f"Faktura {faktura['numer']} na metodzie kasowej: nie wiadomo, czy nabywca "
                        "jest czynnym podatnikiem VAT (brak w wykazie). Od tego zależy termin 180 dni.",
                        kod="rejestr_vat.kasowa_nabywca_nieznany",
                    )
                nabywca_czynny = 1 if czynny else 0
            okres = okres_miesieczny(data_wykonania)
        else:
            okres = okres_miesieczny(
                data_obowiazku_vat(
                    data_wykonania,
                    data_wystawienia,
                    usluga_budowlana=bool(faktura["usluga_budowlana"]),
                    wewnatrzwspolnotowa_dostawa=wdt,
                )
            )
        if faktura["seria"] == "FK":
            okres, gtu, tp = _okres_i_oznaczenia_korekty(conn, faktura, gtu=gtu, tp=tp)
        gtu_wybrane = {f"gtu_{kod}" for kod in kody_gtu(gtu)}
        gtu_wartosci = {pole: (1 if pole in gtu_wybrane else 0) for pole in _GTU_POLA}

        kolumny = [
            "okres", "faktura_sprzedazy_id", "nr_kontrahenta", "nazwa_kontrahenta",
            "dowod_sprzedazy", "data_wystawienia", "data_sprzedazy", "nr_ksef", "off",
            "typ_dokumentu", "tp", "kasowa", "nabywca_czynny",
            *_GTU_POLA,
            *wartosci_kolumn.keys(),
        ]
        wartosci: list[object] = [
            okres,
            faktura_sprzedazy_id,
            "BRAK" if faktura["nabywca_rodzaj_id"] == "brak_id" else faktura["nabywca_nip"],
            faktura["nabywca_nazwa"],
            faktura["numer"],
            faktura["data_wystawienia"],
            faktura["data_sprzedazy"],
            faktura["nr_ksef"],
            1 if faktura["status"] == "offline" else 0,
            "FP" if faktura["faktura_do_paragonu"] else None,
            1 if tp else 0,
            1 if kasowa else 0,
            nabywca_czynny,
            *[gtu_wartosci[pole] for pole in _GTU_POLA],
            *wartosci_kolumn.values(),
        ]
        znaki_zapytania = ", ".join("?" for _ in wartosci)
        cur = conn.execute(
            f"INSERT INTO rejestr_vat_sprzedaz ({', '.join(kolumny)}) VALUES ({znaki_zapytania})",
            wartosci,
        )
        from eliczydlo.core.db import wymagany_lastrowid

        nowy_id = wymagany_lastrowid(cur)
    return nowy_id


def _okres_i_oznaczenia_korekty(
    conn: sqlite3.Connection,
    faktura: sqlite3.Row,
    *,
    gtu: frozenset[str],
    tp: bool,
) -> tuple[str, frozenset[str], bool]:
    """Okres i oznaczenia GTU/TP wiersza rejestru faktury KORYGUJĄCEJ.

    Okres wyznacza `TypKorekty` z XML (kopia w `faktura_sprzedazy
    .typ_korekty`, migracja 0041):
    * 1 — skutek w dacie ujęcia faktury pierwotnej: okres wiersza rejestru
      faktury korygowanej (ten, w którym ją wykazano, nie przeliczany);
    * 2 — skutek w dacie wystawienia korekty: miesiąc daty wystawienia;
    * 3 — w dacie innej: odmowa, bo tej daty FA(3) nie niesie, a program
      jej nie zgaduje (reguła 5).

    GTU i TP przechodzą z wiersza rejestru faktury korygowanej — korekta
    dotyczy tej samej transakcji. Wołający, który podał wartości domyślne
    (brak GTU, `tp=False`), dostaje oznaczenia faktury korygowanej; podane
    jawnie i różne od nich to sprzeczność, nie wybór — odmowa."""
    korygowana = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (faktura["koryguje_fakture_id"],),
    ).fetchone()
    if korygowana is None:
        raise VatJpkError(
            f"Faktura korygująca {faktura['numer']} wskazuje fakturę "
            f"id={faktura['koryguje_fakture_id']}, która nie ma wiersza w rejestrze "
            "VAT sprzedaży — nie ma z czego wziąć okresu ani oznaczeń GTU/TP.", kod="rejestr_vat.korekta_bez_podstawy"
        )
    gtu_korygowanej = frozenset(
        pole[-2:] for pole in _GTU_POLA if korygowana[pole] == 1
    )
    tp_korygowanej = bool(korygowana["tp"])
    podane = kody_gtu(gtu)
    if (podane or tp) and (podane != gtu_korygowanej or tp != tp_korygowanej):
        raise VatJpkError(
            f"Oznaczenia podane dla korekty {faktura['numer']} (GTU {sorted(podane)}, "
            f"TP={tp}) różnią się od oznaczeń faktury korygowanej "
            f"{korygowana['dowod_sprzedazy']} (GTU {sorted(gtu_korygowanej)}, "
            f"TP={tp_korygowanej}). Korekta przejmuje je z faktury korygowanej.", kod="rejestr_vat.korekta_bez_podstawy"
        )

    typ = faktura["typ_korekty"]
    if typ == 1:
        okres = str(korygowana["okres"])
    elif typ == 2:
        okres = okres_miesieczny(date.fromisoformat(faktura["data_wystawienia"]))
    else:
        raise VatJpkError(
            f"Faktura korygująca {faktura['numer']} ma TypKorekty={typ}. Rejestr VAT "
            "obsługuje 1 (okres faktury pierwotnej) i 2 (okres wystawienia korekty); "
            "dla 3 („data inna”) FA(3) nie niesie daty, a program jej nie zgaduje.", kod="rejestr_vat.korekta_bez_podstawy"
        )
    return okres, gtu_korygowanej, tp_korygowanej


def _waliduj_odliczenie(prawo_do_odliczenia: PrawoDoOdliczenia, proporcja: Decimal | None) -> None:
    """Spójność prawa do odliczenia z proporcją. Jedno miejsce dla rejestru
    VAT i dla kosztu KPiR (`vat_nieodliczony`)."""
    if prawo_do_odliczenia == "czesciowe":
        if proporcja is None or not (Decimal("0") < proporcja < Decimal("1")):
            raise ValueError(
                "prawo_do_odliczenia='czesciowe' wymaga 'proporcja' w przedziale "
                "(0, 1) — dla 0 użyj 'brak', dla 1 użyj 'pelne'."
            )
    elif proporcja is not None:
        raise ValueError(
            "'proporcja' ma sens wyłącznie z prawo_do_odliczenia='czesciowe'."
        )


def vat_nieodliczony(
    vat: Decimal, prawo_do_odliczenia: PrawoDoOdliczenia, proporcja: Decimal | None = None
) -> Decimal:
    """Kwota VAT z faktury, której program NIE odlicza: cała przy `'brak'`,
    reszta po proporcji przy `'czesciowe'` (dla pojazdu art. 86a ust. 1:
    50%), zero przy `'pelne'`.

    Ta sama zaokrąglona kwota, którą `zasilanie_zakup` zostawia poza K_41/
    K_43. Art. 22g ust. 3 ustawy o PIT wlicza ją do wartości początkowej
    środka trwałego, a art. 22d ust. 1 porównuje wartość początkową z progiem.
    Poza środkiem trwałym koszt KPiR czerpi tę samą kwotę: art. 23 ust. 1
    pkt 43 lit. a tiret drugie ustawy o PIT (Dz.U. 2026 poz. 592).
    """
    _waliduj_odliczenie(prawo_do_odliczenia, proporcja)
    kwota = _zaokr(_dec(vat))
    if prawo_do_odliczenia == "pelne":
        return Decimal("0")
    if prawo_do_odliczenia == "brak":
        return kwota
    assert proporcja is not None
    return kwota - _zaokr(kwota * proporcja)


def _miesiace_miedzy(poczatek: date, koniec: date) -> int:
    return (koniec.year - poczatek.year) * 12 + koniec.month - poczatek.month


@dataclass(frozen=True)
class DniKursuVatZakupu:
    """Dni, z których bierze się kursy zakupu w walucie (art. 31a ust. 1 i 2 ustawy o VAT
    oraz art. 11a ust. 2 ustawy o PIT)."""

    #: Dzień powstania obowiązku podatkowego (art. 19a ustawy o VAT) z dat faktury.
    obowiazek: date
    #: Dzień, przed którym liczy się kurs VAT: wcześniejszy z obowiązku i wystawienia.
    dzien_powstania: date
    #: Dzień tabeli NBP kursu VAT: ostatni dzień roboczy przed `dzien_powstania`.
    dzien_tabeli_vat: date
    #: Dzień tabeli NBP kursu PIT: ostatni dzień roboczy przed wystawieniem.
    dzien_tabeli_pit: date


def dni_kursu_vat_zakupu(wystawienie: date, wykonanie: date, zaplata: date | None) -> DniKursuVatZakupu:
    """Liczy dni kursów zakupu z dat faktury. Zakup nie jest budowlany, więc obowiązek
    to wcześniejsza z dat wykonania i zapłaty (`data_obowiazku_vat`)."""
    obowiazek = data_obowiazku_vat(
        wykonanie, wystawienie, usluga_budowlana=False, data_zaplaty=zaplata
    )
    dzien_powstania = min(obowiazek, wystawienie)
    return DniKursuVatZakupu(
        obowiazek=obowiazek,
        dzien_powstania=dzien_powstania,
        dzien_tabeli_vat=ostatni_dzien_roboczy_przed(dzien_powstania),
        dzien_tabeli_pit=ostatni_dzien_roboczy_przed(wystawienie),
    )


#: Kolumny `faktura_zakupu`, z których liczy się kurs VAT zakupu w walucie.
_KOLUMNY_KURSU_VAT = (
    "id", "numer_faktury", "waluta", "netto", "vat", "data_wystawienia", "data_wykonania",
    "data_zaplaty", "kurs_nbp", "kurs_vat", "data_obowiazku",
)


def _kurs_z_tekstu(tekst: str) -> Decimal:
    """Kurs zapisany w bazie z przecinkiem (`4,3100`) jako liczba."""
    return Decimal(tekst.replace(",", "."))


def kurs_vat_zakupu(faktura: dict[str, str | None]) -> Decimal:
    """Kurs, którym przelicza się netto i VAT faktury zakupu w walucie na złote dla rejestru VAT.

    Art. 31a ustawy o VAT: kurs ostatniego dnia roboczego przed dniem powstania obowiązku
    (albo wystawienia, gdy wcześniej). Gdy ten dzień tabeli to dzień kursu PIT, bierze się
    kurs PIT z `kurs_nbp`. Gdy różni się, potrzebny jest kurs VAT zapisany w `kurs_vat`, a
    jego dzień obowiązku (`data_obowiazku`) musi być ten, który wyliczają daty faktury, bo
    zapłata mogła go przesunąć. Brak takiego kursu to odmowa; program nie zgaduje kursu."""
    wystawienie = date.fromisoformat(str(faktura["data_wystawienia"]))
    wykonanie = date.fromisoformat(str(faktura["data_wykonania"] or faktura["data_wystawienia"]))
    zaplata = date.fromisoformat(str(faktura["data_zaplaty"])) if faktura["data_zaplaty"] else None
    dni = dni_kursu_vat_zakupu(wystawienie, wykonanie, zaplata)
    if dni.dzien_tabeli_vat == dni.dzien_tabeli_pit:
        if faktura["kurs_nbp"] is None:
            raise VatJpkError(
                f"Faktura zakupu {faktura['numer_faktury']} w walucie {faktura['waluta']} nie ma kursu NBP "
                f"z dnia {dni.dzien_tabeli_pit.isoformat()}, a z niego liczy się także VAT (art. 31a ustawy "
                "o VAT). Program nie zgaduje kursu: uzupełnij go poleceniem "
                f"`kurs uzupelnij --faktura {faktura['id']} --z-nbp`.",
                kod="rejestr_vat.kurs_vat_brak",
            )
        return _kurs_z_tekstu(str(faktura["kurs_nbp"]))
    if faktura["kurs_vat"] is None or faktura["data_obowiazku"] != dni.obowiazek.isoformat():
        raise VatJpkError(
            f"Faktura zakupu {faktura['numer_faktury']} w walucie {faktura['waluta']} ma dzień obowiązku "
            f"{dni.obowiazek.isoformat()}, a jej kurs VAT (art. 31a ustawy o VAT) z tabeli z dnia "
            f"{dni.dzien_tabeli_vat.isoformat()} nie jest zapisany, a kurs PIT jest z innego dnia. "
            "Rejestr VAT nie przyjmie zakupu w złotych po innym kursie. Uzupełnij kurs poleceniem "
            f"`kurs uzupelnij --faktura {faktura['id']} --z-nbp`.",
            kod="rejestr_vat.kurs_vat_brak",
        )
    return _kurs_z_tekstu(str(faktura["kurs_vat"]))


def kwoty_zakupu_pln(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[Decimal, Decimal]:
    """(netto, VAT) faktury zakupu w złotych dla rejestru VAT i dla VAT nieodliczonego w KPiR.

    PLN bez przeliczenia. Waluta obca: oba kwoty po kursie VAT (`kurs_vat_zakupu`), także
    netto, bo art. 31a dotyczy podstawy i podatku. Brak kursu to odmowa przed każdym zapisem."""
    kursor = conn.execute(
        f"SELECT {', '.join(_KOLUMNY_KURSU_VAT)} FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    )
    wiersz = kursor.fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
    faktura = dict(zip(_KOLUMNY_KURSU_VAT, wiersz))
    netto, vat = Decimal(str(faktura["netto"])), Decimal(str(faktura["vat"]))
    if faktura["waluta"] == "PLN":
        return netto, vat
    kurs = kurs_vat_zakupu(faktura)
    return przelicz_na_pln(netto, kurs), przelicz_na_pln(vat, kurs)


def netto_i_vat_zakupu_pln(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[Decimal, Decimal]:
    """(netto, VAT) faktury zakupu w złotych dla wartości środka trwałego i progów (art. 22g ust. 3
    PIT, art. 91 ust. 7a ustawy o VAT). Netto idzie po kursie PIT (`netto_pln`), VAT po kursie VAT
    (`kwoty_zakupu_pln`), tak jak koszt KPiR i rejestr. Faktura KSeF w PLN bez przeliczenia.
    Import usług spoza KSeF: netto i podatek importu już w złotych. Brak kursu PIT to odmowa."""
    wiersz = conn.execute(
        "SELECT zrodlo, waluta, netto, vat, netto_pln, podatek_import_pln FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
    zrodlo, waluta, netto, vat, netto_pln, podatek_importu = wiersz
    if zrodlo == "poza_ksef":
        if netto_pln is None:
            raise VatJpkError(
                f"Faktura zakupu id={faktura_zakupu_id} nie ma netto w złotych (kurs NBP z dnia przed wystawieniem).",
                kod="kpir.brak_kursu_nbp",
            )
        podatek = Decimal(str(podatek_importu)) if podatek_importu is not None else Decimal("0")
        return Decimal(str(netto_pln)), podatek
    if waluta == "PLN":
        return Decimal(str(netto)), Decimal(str(vat))
    if netto_pln is None:
        raise VatJpkError(
            f"Faktura KSeF {faktura_zakupu_id} w walucie {waluta} nie ma kursu NBP z dnia przed wystawieniem, "
            "więc netto w złotych nie jest znane. Program nie zgaduje kursu.",
            kod="kpir.brak_kursu_nbp",
        )
    _, vat_pln = kwoty_zakupu_pln(conn, faktura_zakupu_id)
    return Decimal(str(netto_pln)), vat_pln


def kurs_vat_brakuje(faktura: Mapping[str, object] | sqlite3.Row) -> bool:
    """Czy faktura zakupu w walucie potrzebuje kursu VAT (art. 31a ustawy o VAT) i go nie ma.
    Gdy dzień tabeli VAT to dzień tabeli PIT, kurs VAT to kurs PIT i nic nie brakuje. Gdy różni się,
    kurs VAT musi być zapisany dla dnia obowiązku, który wyliczają daty faktury (zapłata go przesuwa)."""
    wystawienie = date.fromisoformat(str(faktura["data_wystawienia"]))
    wykonanie = date.fromisoformat(str(faktura["data_wykonania"] or faktura["data_wystawienia"]))
    zaplata = date.fromisoformat(str(faktura["data_zaplaty"])) if faktura["data_zaplaty"] else None
    dni = dni_kursu_vat_zakupu(wystawienie, wykonanie, zaplata)
    if dni.dzien_tabeli_vat == dni.dzien_tabeli_pit:
        return False
    return faktura["kurs_vat"] is None or faktura["data_obowiazku"] != dni.obowiazek.isoformat()


def zasilanie_zakup(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    prawo_do_odliczenia: PrawoDoOdliczenia = "pelne",
    proporcja: Decimal | None = None,
    srodek_trwaly: bool = False,
    dokument_zakupu: DokumentZakupu | None = None,
    imp: bool = False,
    kwoty_pln: tuple[Decimal, Decimal] | None = None,
) -> int | None:
    """Zasila `rejestr_vat_zakup` z jednej faktury zakupu.

    `prawo_do_odliczenia`:
    - `'pelne'` — cała kwota VAT trafia do K_41 (środek trwały) albo
      K_43 (pozostałe towary/usługi), netto bez zmian do K_40/K_42.
    - `'czesciowe'` — `proporcja` (Decimal, 0 < p < 1: prewspółczynnik
      art. 86 ust. 2a albo współczynnik art. 90 ustawy o VAT) mnoży
      wyłącznie kwotę VAT do odliczenia (K_41/K_43); netto do K_40/K_42
      wykazywane w PEŁNEJ wysokości (tak liczy to schema — K_40/K_42 to
      wartość netto zakupu, nie "netto do odliczenia").
    - `'brak'` — K_40..K_43 pozostają puste. Faktura zostaje w tym
      rejestrze (audyt), ale generator JPK (`jpk.v7m`) pomija taki wiersz
      w ewidencji zakupu — bez prawa do odliczenia nie ma podstawy do
      wykazania żadnej kwoty K_40-K_43.

    `kwoty_pln` — (netto, VAT) w złotych, już przeliczone przez wołającego (dekret
    księgi handlowej). Bez nich rejestr sam przelicza faktury w walucie kursem VAT
    (`kwoty_zakupu_pln`, art. 31a) i bez kursu odmawia, zanim cokolwiek zapisze.

    Zwraca `None` (bez zapisu), jeśli sprzedawcą jest
    `NAZWA_SPRZEDAWCY_TESTOWEGO` (syntetyczna faktura testowa z
    api-test.ksef.mf.gov.pl — analogicznie do `kpir.model.zaksieguj_fakture_zakupu`).

    Idempotentne: ponowne wywołanie dla tej samej faktury zwraca id już
    istniejącego wiersza.

    Walidacja argumentów (`prawo_do_odliczenia`/`proporcja`) zostaje PRZED
    transakcją — jej wynik nie zależy od stanu bazy, więc nie ma po co
    trzymać blokady pisarza na czas jej wykonania. Wszystko, co bazy
    dotyka — sprawdzenie idempotencji, odczyt faktury i zapis — jest w
    jednej transakcji."""
    _waliduj_odliczenie(prawo_do_odliczenia, proporcja)

    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        istniejacy = conn.execute(
            "SELECT id FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        if istniejacy is not None:
            return istniejacy["id"]

        faktura = conn.execute(
            "SELECT * FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if faktura is None:
            raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
        if faktura["sprzedawca_nazwa"] == NAZWA_SPRZEDAWCY_TESTOWEGO:
            return None

        # faktura_zakupu.netto/vat to TEXT (Decimal) od migracji 0009 — do
        # wcześniej były REAL, co przeciekałoby jako "1000.0" zamiast "1000.00"
        # do kolumn K_xx tego modułu. Zaokrąglenie do grosza zostaje jako
        # zabezpieczenie granicy modułu, nie jako obejście typu kolumny.
        if kwoty_pln is None:
            netto_pln, vat_pln = kwoty_zakupu_pln(conn, faktura_zakupu_id)
            netto = _zaokr(netto_pln)
            vat = _zaokr(vat_pln)
        else:
            netto = _zaokr(kwoty_pln[0])
            vat = _zaokr(kwoty_pln[1])

        k_netto: Decimal | None
        k_vat: Decimal | None
        if prawo_do_odliczenia == "brak":
            k_netto = None
            k_vat = None
        elif prawo_do_odliczenia == "pelne":
            k_netto = netto
            k_vat = vat
        else:  # 'czesciowe'
            assert proporcja is not None
            k_netto = netto
            k_vat = _zaokr(vat * proporcja)

        kol_netto, kol_vat = ("k_40", "k_41") if srodek_trwaly else ("k_42", "k_43")

        # Zakup z KSeF: dzień wpływu to dzień przydzielenia numeru KSeF
        # (data_nadania_numeru, art. 106na ust. 3 ustawy o VAT), a nie moment
        # przyjęcia faktury do systemu. Okres odliczenia to późniejszy z miesiąca
        # wpływu i miesiąca wykonania (art. 86 ust. 10 i 10b pkt 1); wykonanie
        # więcej niż trzy okresy po wpływie wychodzi poza art. 86 ust. 11, więc
        # odmowa. Zakup spoza KSeF zostaje przy dniu przyjęcia do systemu.
        # KSeF zapisuje chwilę w UTC; rejestr i `DataWplywu` w JPK to dzień w Polsce.
        if faktura["zrodlo"] == "ksef":
            dzien_wplywu = dzien_w_polsce(faktura["data_nadania_numeru"])
            wykonanie = date.fromisoformat(faktura["data_wykonania"] or faktura["data_wystawienia"])
            if _miesiace_miedzy(dzien_wplywu, wykonanie) > 3:
                raise VatJpkError(
                    f"Wykonanie {wykonanie.isoformat()} jest więcej niż trzy okresy po wpływie "
                    f"faktury {faktura['numer_faktury']} ({dzien_wplywu.isoformat()}). Art. 86 ust. 11 "
                    "ustawy o VAT daje na późniejsze odliczenie najwyżej trzy okresy, więc program "
                    "nie wpisuje tego zakupu do rejestru.",
                    kod="rejestr_vat.okres_po_trzech_okresach",
                )
            okres = okres_miesieczny(max(dzien_wplywu, wykonanie))
        else:
            dzien_wplywu = dzien_w_polsce(faktura["data_przyjecia_ksef"])
            okres = okres_miesieczny(dzien_wplywu)

        # Metoda kasowa nabywcy (art. 86 ust. 10e ustawy o VAT): odliczenie idzie w okresie zapłaty.
        # Wiersz niesie kwoty faktury, a JPK bierze z niego części z zapłat (`podatki.vat_kasowy`).
        # Przeliczenie zapłat na złote wymagałoby kursu z dnia zapłaty, którego program nie zna.
        kasowy = podatki_profil.metoda_kasowa_w_dniach(conn, [dzien_wplywu]) is True
        if kasowy and faktura["waluta"] != "PLN":
            raise VatJpkError(
                f"Faktura zakupu {faktura['numer_faktury']} jest w walucie {faktura['waluta']}, a dostawca "
                "rozlicza się w metodzie kasowej. Program rozlicza taki zakup tylko w złotych: kurs zapłaty "
                "nie jest znany, więc wpis zakupu nie powstaje.",
                kod="rejestr_vat.kasowy_zakup_waluta",
            )
        cur = conn.execute(
            f"""
            INSERT INTO rejestr_vat_zakup (
                okres, faktura_zakupu_id, nr_dostawcy, nazwa_dostawcy, dowod_zakupu,
                data_zakupu, data_wplywu, nr_ksef, off, dokument_zakupu, imp,
                prawo_do_odliczenia, proporcja_odliczenia, srodek_trwaly, kasowa,
                {kol_netto}, {kol_vat}
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres,
                faktura_zakupu_id,
                faktura["sprzedawca_nip"],
                faktura["sprzedawca_nazwa"] or faktura["sprzedawca_nip"] or "nieznany",
                faktura["numer_faktury"],
                faktura["data_wystawienia"],
                dzien_wplywu.isoformat(),
                faktura["nr_ksef"],
                0,
                dokument_zakupu,
                1 if imp else 0,
                prawo_do_odliczenia,
                str(proporcja) if proporcja is not None else None,
                1 if srodek_trwaly else 0,
                1 if kasowy else 0,
                str(k_netto) if k_netto is not None else None,
                str(k_vat) if k_vat is not None else None,
            ),
        )
        from eliczydlo.core.db import wymagany_lastrowid

        nowy_id = wymagany_lastrowid(cur)
    return nowy_id
