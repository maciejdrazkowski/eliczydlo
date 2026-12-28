"""Odtworzenie `DaneFaktury` z zapisanego na dysku XML FA(3).

KONTEKST: wizualizacja PDF faktury sprzedaży powstaje DOKŁADNIE RAZ, w
`uslugi.faktury.wystaw_i_zaksieguj`, z numerem KSeF znanym w tamtej
chwili. Faktura wystawiona w trybie offline24 dostaje numer KSeF DOPIERO
PÓŹNIEJ — przy `ksef dosylka` albo `ksef rozstrzygnij`. PDF na dysku
zostaje wtedy nieaktualny: mówi, że numeru KSeF nie ma, choć faktura go
ma. Żeby ten PDF dało się odtworzyć z aktualnym numerem, potrzeba
`DaneFaktury` — a te dotąd istniały tylko w pamięci w chwili wystawiania.

`dane_z_fa3` jest ODWROTNOŚCIĄ `faktury.fa3.buduj_fa3`: czyta z XML
dokładnie te pola, które `buduj_fa3` do niego zapisuje W POSTACI
ODWRACALNEJ. Trzy pola `DaneFaktury`/`PozycjaFaktury` — jedno z nich OD
ZADANIA TEŻ trafia do XML — mimo to przychodzą argumentami tej
funkcji, nie z parsowania:

* `PozycjaFaktury.zalacznik_15` — wchodzi do XML wyłącznie ZBIORCZO, jako
  jeden bit `P_18A` (obowiązkowy MPP) policzony dla całej faktury
  (`DaneFaktury.czy_mpp_obowiazkowy`), więc z samego `P_18A` nie da się
  odtworzyć, KTÓRA pozycja była z załącznika 15.
* `DaneFaktury.usluga_budowlana` — nie ma żadnego odpowiednika w schemie
  FA(3) w ogóle (decyduje wyłącznie o moment powstania obowiązku
  podatkowego po stronie tego programu, art. 19a ust. 5 pkt 3 lit. a
  ustawy o VAT — MF nie prosi o ten znacznik w samym XML).
* `DaneFaktury.rachunek_iban`/`rachunek_bank` — OD ZADANIA
   WCHODZI do XML (`Fa/Platnosc/RachunekBankowy`, gdy `rachunek_iban`
  nie jest `None`), ale NIE w postaci bajt-w-bajt odwracalnej: `NrRB`
  niesie numer PO normalizacji (`faktury.fa3._numer_rachunku_do_xml` —
  spacje i myślniki zdjęte, wielkie litery), a `rachunek_bankowy.iban`
  (migracja 0026) trzyma numer W POSTACI, W JAKIEJ PODAŁ GO CZŁOWIEK.
  Sparsowanie `NrRB` z powrotem dałoby właściwą TREŚĆ, ale mogłoby
  stracić oryginalne formatowanie źródła — a jedyny konsument poza
  samym XML (PDF, `faktury.wizualizacja`) i tak czyta ten sam snapshot
  wprost z bazy, więc parsowanie nie dałoby niczego poza ryzykiem.
  Snapshot zostaje więc jedynym źródłem: `faktura_sprzedazy.
  rachunek_bankowy_iban`/`rachunek_bankowy_bank`.

Wszystkie pozostałe pola `PozycjaFaktury`/`DaneFaktury` (nazwa, ilość,
jm, cena netto, stawka VAT, numer, daty, miejsce wystawienia, strony,
tryb VAT, termin płatności) mają w XML odpowiednik odwracalny wprost —
`wartosc_netto`/`kwota_vat`/`wartosc_brutto` to properties liczone z
ilości i ceny netto (patrz `faktury.model.PozycjaFaktury`), więc nie są
osobnymi polami do odtworzenia.

`sprawdz_odtworzenie` jest strażą tego modułu, nie dodatkiem: odtworzenie,
którego nie da się potwierdzić bajt w bajt wobec oryginału, ODMAWIA
(wyjątek), zamiast zwrócić „prawie to samo" — ten PDF idzie do
kontrahenta.

Moduł jest CELOWO nigdzie w programie nie podpięty — integracja
(przebudowanie PDF przy dosłaniu/rozstrzygnięciu KSeF) jest osobnym
zadaniem."""

from __future__ import annotations

import copy
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from functools import lru_cache
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

from lxml import etree

from eliczydlo.bledy import FakturyError, VatJpkError

from eliczydlo.faktury.fa3 import _NS_MAIN, buduj_fa3
from eliczydlo.faktury.model import (
    _GRUPA_STAWKI,
    RodzajIdentyfikatora,
    KLUCZ_NR_VAT_UE_OSTATNIEGO,
    KRAJE_UE,
    PODSTAWA_ZWOLNIENIA_SME,
    PODSTAWA_ZWOLNIENIA_UST_9,
    STAWKI_ZALICZKI,
    TYPY_KOREKTY,
    DaneFaktury,
    DaneKorekty,
    DaneZaliczki,
    KursNbp,
    Podmiot,
    PodmiotTrzeci,
    PozycjaFaktury,
    RodzajKorygowanej,
    StawkaZaliczki,
    Sumy,
    TrybVAT,
    TypKorekty,
    ZaliczkaRozliczana,
    prefiks_vat_ue,
)
from eliczydlo.oss.model import STAWKA_VAT_POZA_KRAJEM, OssPozycja, czy_konsument_z_ue

_NS: dict[str, str] = {"f": _NS_MAIN}

#: Jedyna ścieżka, po której FA(3) niesie termin płatności. Stała, bo
#: `dane_z_fa3` i `termin_platnosci_z_xml` muszą czytać dokładnie ten
#: sam element — rozjazd oznaczałby dwa różne źródła prawdy o terminie.
_SCIEZKA_TERMINU = "f:Platnosc/f:TerminPlatnosci/f:Termin"
#: Zapłaty zapisane w dokumencie FA(3) (`Platnosc`): całość z datą albo części z kwotą i datą.
_SCIEZKA_ZAPLACONO = "f:Platnosc/f:Zaplacono"
_SCIEZKA_DATA_ZAPLATY = "f:Platnosc/f:DataZaplaty"
_SCIEZKA_ZNACZNIK_CZESCIOWEJ = "f:Platnosc/f:ZnacznikZaplatyCzesciowej"
_SCIEZKA_ZAPLATA_CZESCIOWA = "f:Platnosc/f:ZaplataCzesciowa"
#: Metoda kasowa sprzedawcy (art. 21 ust. 1 ustawy o VAT): adnotacja P_16 = 1 w FA(3).
_SCIEZKA_METODA_KASOWA = "f:Adnotacje/f:P_16"

#: Format `Naglowek/DataWytworzeniaFa` — musi zgadzać się dokładnie z
#: `wytworzenie.strftime` w `faktury.fa3.buduj_fa3`, inaczej
#: `sprawdz_odtworzenie` nigdy nie potwierdziłby żadnego XML.
_FORMAT_DATY_WYTWORZENIA = "%Y-%m-%dT%H:%M:%SZ"


def _wymagany(element: etree._Element | None, opis: str) -> etree._Element:
    if element is None:
        raise ValueError(f"XML FA(3): brakuje elementu {opis} — plik nie wygląda na własny FA(3).")
    return element


def _tekst(rodzic: etree._Element, sciezka: str) -> str:
    element = rodzic.find(sciezka, _NS)
    _wymagany(element, sciezka)
    assert element is not None  # dla mypy — _wymagany już to sprawdził
    if element.text is None:
        raise ValueError(f"XML FA(3): element {sciezka} jest pusty.")
    return element.text


def _tekst_opcjonalny(rodzic: etree._Element, sciezka: str) -> str | None:
    element = rodzic.find(sciezka, _NS)
    if element is None:
        return None
    return element.text


def _kod_stawki_z_linii(kod: str) -> str:
    """Odwrotność `faktury.fa3._kod_stawki_linii`: `"0 KR"` (jedyny kod,
    jaki `TStawkaPodatku` dopuszcza dla 0% krajowego) wraca do `"0"`,
    reszta kodów wraca bez zmian."""
    return "0" if kod == "0 KR" else kod


#: P_19C to jedno zdanie: podstawa, numer EX i państwo (`faktury.fa3.buduj_fa3`). Program
#: wpisuje je z tych samych pól co odtworzenie, więc dopasowanie jest pełne, bez luzu.
_RE_P_19C = re.compile(
    rf"{re.escape(PODSTAWA_ZWOLNIENIA_SME)}, numer EX (?P<ex>PL[A-Z0-9]+EX), "
    r"państwo (?P<kraj>[A-Z]{2})"
)


def _zwolnienie_sme_z_fa(zwolnienie: etree._Element) -> tuple[str, str] | None:
    """Państwo i numer EX zwolnienia SME (art. 113b ust. 1) z P_19C. Brak P_19C to `None`,
    a P_19C w innym kształcie to `ValueError`: program nie odtwarza po cichu XML, którego nie wystawił."""
    element = zwolnienie.find("f:P_19C", _NS)
    if element is None:
        return None
    dopasowanie = _RE_P_19C.fullmatch(element.text or "")
    if dopasowanie is None:
        raise ValueError(f"XML FA(3): P_19C {element.text!r} nie ma postaci zwolnienia SME.")
    return dopasowanie.group("kraj"), dopasowanie.group("ex")


def _znacznik_z_xml(rodzic: etree._Element, sciezka: str) -> bool:
    """Odwrotność `faktury.fa3._znacznik_xml`: „1” to Tak, „2” to Nie. Inna wartość to dokument,
    którego program nie wystawia, więc odmowa."""
    wartosc = _tekst(rodzic, sciezka)
    if wartosc == "1":
        return True
    if wartosc == "2":
        return False
    raise ValueError(f"XML FA(3): znacznik {sciezka} ma wartość {wartosc!r}; dozwolone są 1 i 2.")


def _podmiot3_z_xml(element: etree._Element) -> PodmiotTrzeci:
    """Odwrotność `faktury.fa3._podmiot3`. Podmiot3 z innym identyfikatorem niż NIP, z adresem albo z rolą
    spoza 8 i 10 to dokument, którego program nie odtwarza: odmowa, nie zgadywanie."""
    dane_id = _wymagany(element.find("f:DaneIdentyfikacyjne", _NS), "Podmiot3/DaneIdentyfikacyjne")
    if dane_id.find("f:NIP", _NS) is None:
        raise ValueError("XML FA(3): Podmiot3 bez NIP (ID-Wew, NrID albo VAT UE) nie jest odtwarzany przez program.")
    return PodmiotTrzeci(
        rola=int(_tekst(element, "f:Rola")),
        nip=_tekst(dane_id, "f:NIP"),
        nazwa=_tekst(dane_id, "f:Nazwa"),
    )


def _podmiot(element: etree._Element, nabywca: bool = False, konsument_oss: bool = False) -> Podmiot:
    """Strona dokumentu. Nabywca (`nabywca=True`) może nie mieć elementu `NIP`: `faktury.fa3` wpisuje wtedy jeden
    z wyborów `BrakID`, `KodUE`+`NrVatUE` albo `KodKraju`+`NrID`. Brak wszystkich trzech to odmowa, a nie pusty NIP.
    Pusty element `<NIP/>` zostaje błędem. Sprzedawca zawsze musi mieć NIP. `konsument_oss` mówi, że faktura niesie
    sprzedaż OSS, bo wtedy konsument z UE dostaje `BrakID` i kod kraju inny niż PL."""
    dane_id = _wymagany(element.find("f:DaneIdentyfikacyjne", _NS), "DaneIdentyfikacyjne")
    adres = _wymagany(element.find("f:Adres", _NS), "Adres")
    kod_kraju = _tekst(adres, "f:KodKraju")
    rodzaj_id: RodzajIdentyfikatora = "nip"
    if not nabywca or dane_id.find("f:NIP", _NS) is not None:
        nip = _tekst(dane_id, "f:NIP")
    elif dane_id.find("f:BrakID", _NS) is not None:
        # BrakID z UE odtwarza się tylko jako konsument przy sprzedaży OSS (ta sprzedaż wymaga oznaczenia OSS na
        # każdej pozycji, `oss.sprzedaz`). Z innego kraju i z PL BrakID to krajowy albo spoza UE nabywca bez numeru.
        if kod_kraju != "PL" and kod_kraju in KRAJE_UE and not (
            konsument_oss and czy_konsument_z_ue(kod_kraju, "brak_id", KRAJE_UE)
        ):
            raise ValueError(
                "XML FA(3): nabywca z BrakID z kraju UE innego niż PL, bez sprzedaży OSS konsumenta. "
                "Tylko krajowy BrakID (PL) i konsument z UE przy OSS odtwarza się z BrakID. "
                "Odtworzenie PDF takiej faktury nie jest obsługiwane."
            )
        nip = ""
        rodzaj_id = "brak_id"
    elif dane_id.find("f:KodUE", _NS) is not None:
        # `KodUE` to prefiks VAT UE kraju (dla Grecji EL), zapisany z tego samego kraju co `Adres/KodKraju`. Rozjazd
        # to odmowa: z samego prefiksu nie wiadomo, który kraj jest prawdziwy.
        kod_ue = _tekst(dane_id, "f:KodUE")
        if kod_ue != prefiks_vat_ue(kod_kraju):
            raise ValueError(
                f"XML FA(3): nabywca ma KodUE {kod_ue!r}, a adres kraj {kod_kraju!r} (prefiks {prefiks_vat_ue(kod_kraju)!r})."
            )
        nip = _tekst(dane_id, "f:NrVatUE")
        rodzaj_id = "vat_ue"
    elif dane_id.find("f:NrID", _NS) is not None:
        # `KodKraju` w `DaneIdentyfikacyjne` musi być tym samym krajem co w adresie, inaczej nie wiadomo, który to kraj.
        kod_kraju_id = _tekst(dane_id, "f:KodKraju")
        if kod_kraju_id != kod_kraju:
            raise ValueError(
                f"XML FA(3): nabywca ma KodKraju {kod_kraju_id!r} w identyfikatorze, a {kod_kraju!r} w adresie."
            )
        nip = _tekst(dane_id, "f:NrID")
        rodzaj_id = "nr_id"
    else:
        raise ValueError(
            "XML FA(3): nabywca nie ma NIP, BrakID, KodUE ani NrID — plik nie wygląda na własny FA(3)."
        )
    return Podmiot(
        nip=nip,
        nazwa=_tekst(dane_id, "f:Nazwa"),
        adres_l1=_tekst(adres, "f:AdresL1"),
        adres_l2=_tekst(adres, "f:AdresL2"),
        kod_kraju=kod_kraju,
        rodzaj_id=rodzaj_id,
    )


#: `RodzajFaktury` korekty w FA(3) → rodzaj korygowanej faktury (odwrotność `faktury.fa3._RODZAJ_KOREKTY`).
_RODZAJ_KOREKTY_Z_XML: dict[str, RodzajKorygowanej] = {"KOR": "VAT", "KOR_ZAL": "ZAL", "KOR_ROZ": "ROZ"}
#: Wartości `faktura_zakupu.rodzaj_faktury` (z KSeF), przy których XML może być korektą. Inne nie są korektami, więc
#: grupowanie korekt nie czyta ich plików.
RODZAJE_KOREKTY_W_BAZIE: frozenset[str] = frozenset(_RODZAJ_KOREKTY_Z_XML)


def _korekta_z_fa(
    fa: etree._Element, *, naleznosc_korygowanej: Decimal | None, zalacznik_15_korygowanej: bool
) -> DaneKorekty | None:
    """Odwrotność `faktury.fa3._korekta`: `None` dla `RodzajFaktury=VAT`, `DaneKorekty` dla korekty. Należność
    i załącznik nr 15 korekty KOR nie są w XML korekty, tylko w fakturze korygowanej: przychodzą argumentami.
    Każdy inny rodzaj to plik, którego ten program nie wystawia — odmowa, nie zgadywanie."""
    rodzaj = _tekst(fa, "f:RodzajFaktury")
    if rodzaj in ("VAT", "ZAL", "ROZ"):
        return None
    if rodzaj not in _RODZAJ_KOREKTY_Z_XML:
        raise ValueError(
            f"XML FA(3): RodzajFaktury={rodzaj!r} — program odtwarza VAT, ZAL, ROZ "
            "i korekty KOR, KOR_ZAL, KOR_ROZ."
        )
    typ = int(_tekst(fa, "f:TypKorekty"))
    if typ not in TYPY_KOREKTY:
        raise ValueError(f"XML FA(3): nieznany TypKorekty={typ}.")
    typ_korekty: TypKorekty = 1 if typ == 1 else 2 if typ == 2 else 3
    dane_kor = _wymagany(fa.find("f:DaneFaKorygowanej", _NS), "DaneFaKorygowanej")
    if rodzaj == "KOR":
        if naleznosc_korygowanej is None:
            raise ValueError(
                "XML FA(3): korekta KOR nie niesie należności faktury korygowanej, a od niej zależy P_18A. "
                "Odtwarza ją `odtworz_z_bazy` z faktury korygowanej."
            )
        kwota_przed = naleznosc_korygowanej
        zalacznik_15 = zalacznik_15_korygowanej
    elif rodzaj == "KOR_ROZ":
        kwota_przed = Decimal(_tekst(fa, "f:P_15ZK"))
        # P_18A = "1" tylko przy pozycji z załącznika nr 15 w zamówieniu; przy "2" wynik jest ten sam bez niej.
        zalacznik_15 = _tekst(fa, "f:Adnotacje/f:P_18A") == "1"
    else:
        kwota_przed = None
        zalacznik_15 = False
    return DaneKorekty(
        przyczyna=_tekst(fa, "f:PrzyczynaKorekty"),
        typ=typ_korekty,
        data_wystawienia_korygowanej=date.fromisoformat(
            _tekst(dane_kor, "f:DataWystFaKorygowanej")
        ),
        numer_korygowanej=_tekst(dane_kor, "f:NrFaKorygowanej"),
        nr_ksef_korygowanej=_tekst(dane_kor, "f:NrKSeFFaKorygowanej"),
        rodzaj_korygowanej=_RODZAJ_KOREKTY_Z_XML[rodzaj],
        zaliczka_przed=_zaliczka_przed_z_fa(fa) if rodzaj == "KOR_ZAL" else None,
        kwota_przed=kwota_przed,
        zalacznik_15_zamowienia=zalacznik_15,
    )


def _zaliczka_z_fa(fa: etree._Element) -> DaneZaliczki | None:
    """Odwrotność `faktury.fa3` dla `RodzajFaktury=ZAL`: kwota zapłaty z `P_15`,
    stawka z jedynej grupy `P_13_x` (kwota netto zaliczki), której towarzyszy
    `P_14_x`. Podatek nie jest czytany z XML: `DaneZaliczki` liczy go z wzoru,
    a równość z dokumentem sprawdza `sprawdz_odtworzenie`. `None` dla VAT i KOR."""
    rodzaj = _tekst(fa, "f:RodzajFaktury")
    if rodzaj not in ("ZAL", "KOR_ZAL"):
        return None
    kwota = Decimal(_tekst(fa, "f:P_15"))
    if rodzaj == "KOR_ZAL":
        # P_15 korekty to różnica, więc zaliczka po korekcie = kwota przed korektą + różnica.
        kwota += Decimal(_tekst(fa, "f:P_15ZK"))
    # `P_6` niesie datę otrzymania zapłaty, gdy różni się od daty wystawienia
    # (`faktury.fa3`); bez niego data otrzymania jest datą wystawienia.
    data_otrzymania = _tekst_opcjonalny(fa, "f:P_6") or _tekst(fa, "f:P_1")
    return DaneZaliczki(
        kwota_zaplaty=kwota,
        stawka=_stawka_zaliczki_z_fa(fa),
        data_otrzymania=date.fromisoformat(data_otrzymania),
    )


def _zaliczka_przed_z_fa(fa: etree._Element) -> DaneZaliczki:
    """Stan zaliczki PRZED korektą KOR_ZAL: kwota z `P_15ZK`, ta sama stawka i data co po korekcie."""
    po = _zaliczka_z_fa(fa)
    assert po is not None
    return DaneZaliczki(
        kwota_zaplaty=Decimal(_tekst(fa, "f:P_15ZK")),
        stawka=po.stawka,
        data_otrzymania=po.data_otrzymania,
    )


def _stawka_zaliczki_z_fa(fa: etree._Element) -> StawkaZaliczki:
    """Stawka S_P zaliczki (ZAL i KOR_ZAL) z jedynej grupy `P_13_x`."""
    grupy = [
        stawka
        for stawka, (grupa, _ma_p14) in _GRUPA_STAWKI.items()
        if fa.find(f"f:P_13_{grupa}", _NS) is not None
    ]
    # `grupy == [s]`: dokładnie jedna grupa, i to dopuszczalna stawka zaliczki
    # (zw obok 23 odmawia), a jednocześnie zawęża typ do `StawkaZaliczki`.
    stawka = next((s for s in STAWKI_ZALICZKI if grupy == [s]), None)
    if stawka is None:
        raise ValueError(
            "XML FA(3): faktura zaliczkowa musi mieć jedną grupę P_13_x · stawka 23, 8, 5 albo 0."
        )
    return stawka


def _sumy_zapisane_z_fa(fa: etree._Element) -> Sumy:
    """Sumy faktury wprost z XML: netto i VAT każdej grupy `P_13_x`/`P_14_x`, podatek państwa z `P_14_5` i brutto z `P_15`.

    Używa się jej dla dokumentów z `regula_sum = 1` (migracja 0433). Bieżąca reguła liczy ROZ i OSS inaczej, więc dla
    takiego dokumentu źródłem kwot jest sam XML, który poszedł do KSeF. OSS nowej reguły niesie netto w `P_13_5`
    i podatek państwa w `P_14_5`; stara reguła ma je w `P_13_8` bez podatku państwa. Obie postacie czyta ta sama funkcja."""
    per_stawka: dict[str, tuple[Decimal, Decimal, Decimal]] = {}
    for stawka, (grupa, ma_p14) in _GRUPA_STAWKI.items():
        netto_grupy = _tekst_opcjonalny(fa, f"f:P_13_{grupa}")
        netto = Decimal(netto_grupy) if netto_grupy is not None else Decimal("0.00")
        if stawka == STAWKA_VAT_POZA_KRAJEM and _tekst_opcjonalny(fa, "f:P_13_5") is not None:
            netto += Decimal(_tekst(fa, "f:P_13_5"))
        if netto_grupy is None and netto == 0:
            continue
        vat = Decimal(_tekst(fa, f"f:P_14_{grupa}")) if ma_p14 else Decimal("0.00")
        per_stawka[stawka] = (netto, vat, netto + vat)
    panstwa = _tekst_opcjonalny(fa, "f:P_14_5")
    vat_panstwa = Decimal(panstwa) if panstwa is not None else Decimal("0.00")
    netto = sum((n for n, _v, _b in per_stawka.values()), Decimal("0.00"))
    vat = sum((v for _n, v, _b in per_stawka.values()), Decimal("0.00"))
    brutto = Decimal(_tekst(fa, "f:P_15"))
    if brutto != netto + vat + vat_panstwa:
        raise ValueError(
            f"XML FA(3): P_15 {brutto} nie równa się sumie P_13, P_14 i podatkowi państwa "
            f"({netto + vat + vat_panstwa})."
        )
    mpp = _tekst(fa, "f:Adnotacje/f:P_18A") == "1"
    return Sumy(
        per_stawka=per_stawka,
        netto=netto,
        vat=vat,
        brutto=brutto,
        mpp_obowiazkowy=mpp,
        mpp_obowiazkowy_opis=(
            "obowiązkowy mechanizm podzielonej płatności (MPP)"
            if mpp
            else "mechanizm podzielonej płatności nieobowiązkowy"
        ),
        vat_panstwa=vat_panstwa,
    )


def dane_z_fa3(
    xml_bytes: bytes,
    *,
    zalacznik_15_wierszy: Sequence[bool],
    usluga_budowlana: bool,
    usluga_art19a_5pkt4: bool = False,
    usluga_art19a_ust3_4: bool = False,
    usluga_okresowa: bool = False,
    potwierdzenie_wywozu: bool = False,
    rachunek_iban: str | None = None,
    rachunek_bank: str | None = None,
    faktura_do_paragonu: bool = False,
    rozliczone_zaliczki: tuple[ZaliczkaRozliczana, ...] = (),
    towar_zal15_wierszy: Sequence[bool | None] | None = None,
    oss_wierszy: Sequence[OssPozycja | None] | None = None,
    sumy_zapisane_z_xml: bool = False,
    naleznosc_korygowanej: Decimal | None = None,
    zalacznik_15_korygowanej: bool = False,
    waluta: str = "PLN",
    kurs: KursNbp | None = None,
    kurs_pit: KursNbp | None = None,
    dostawa_srodka_trwalego: bool | None = None,
) -> DaneFaktury:
    """Odtwarza `DaneFaktury` z bajtów XML FA(3) wygenerowanego przez
    `faktury.fa3.buduj_fa3` dla tej samej faktury.

    `zalacznik_15_wierszy` — flaga `PozycjaFaktury.zalacznik_15` per
    wiersz, W KOLEJNOŚCI `NrWierszaFa` (1, 2, 3, ...) — XML jej nie niesie
    per pozycja (patrz docstring modułu). Długość musi się zgadzać z
    liczbą `FaWiersz` w dokumencie.

    Wywołujący, który nie ma skąd wziąć tych flag inaczej niż z bazy,
    powinien użyć `odtworz_z_bazy`.

    `waluta`, `kurs`, `kurs_pit` — z bazy (kolumny `faktura_sprzedazy`). XML niesie `KodWaluty` i `KursWaluty`
    na wierszu, ale bez tabeli NBP i daty publikacji, więc kursów z samego XML nie da się odtworzyć. `KodWaluty`
    musi zgadzać się z `waluta`, a faktura obca bez `kurs` to odmowa.

    `dostawa_srodka_trwalego` — flaga z kolumny `faktura_sprzedazy`. Programu nie ma w XML FA(3), więc nie da się jej
    odtworzyć z bajtów; wołający podaje ją z bazy. `None` to brak odpowiedzi, nie „nie”."""
    root = etree.fromstring(xml_bytes)

    naglowek = _wymagany(root.find("f:Naglowek", _NS), "Naglowek")
    fa = _wymagany(root.find("f:Fa", _NS), "Fa")
    kod_waluty = _tekst(fa, "f:KodWaluty")
    if kod_waluty != waluta:
        raise ValueError(
            f"XML FA(3) ma KodWaluty {kod_waluty!r}, a waluta faktury w bazie to {waluta!r}."
        )

    podmiot1 = _wymagany(root.find("f:Podmiot1", _NS), "Podmiot1")
    podmiot2 = _wymagany(root.find("f:Podmiot2", _NS), "Podmiot2")

    data_wystawienia = date.fromisoformat(_tekst(fa, "f:P_1"))
    # Faktura z okresem rozliczeniowym (art. 19a ust. 5 pkt 4) niesie `OkresFa` zamiast `P_6`; data sprzedaży to
    # koniec okresu (`P_6_Do`), a sam element jest znacznikiem takiej faktury.
    okres = fa.find("f:OkresFa", _NS)
    okres_od = date.fromisoformat(_tekst(okres, "f:P_6_Od")) if okres is not None else None
    okres_do = date.fromisoformat(_tekst(okres, "f:P_6_Do")) if okres is not None else None
    p_6 = _tekst(okres, "f:P_6_Do") if okres is not None else _tekst_opcjonalny(fa, "f:P_6")
    # `buduj_fa3` pomija `P_6` całkowicie, gdy `data_sprzedazy ==
    # data_wystawienia` (patrz warunek `if dane.data_sprzedazy !=
    # dane.data_wystawienia` w tamtym module) — brak elementu jest więc
    # ODWRACALNIE równoznaczny z "taka sama data", nie "nieznana".
    data_sprzedazy = date.fromisoformat(p_6) if p_6 is not None else data_wystawienia

    zwolnienie = _wymagany(fa.find("f:Adnotacje/f:Zwolnienie", _NS), "Adnotacje/Zwolnienie")
    tryb_vat: TrybVAT
    if zwolnienie.find("f:P_19", _NS) is not None:
        tryb_vat = "zwolniony_113"
    else:
        _wymagany(zwolnienie.find("f:P_19N", _NS), "Adnotacje/Zwolnienie/P_19N")
        tryb_vat = "vat"

    termin = _tekst_opcjonalny(fa, _SCIEZKA_TERMINU)
    termin_platnosci = date.fromisoformat(termin) if termin is not None else None

    # Pozycje: `FaWiersz` dla VAT i KOR; dla ZAL zamówienie w `Zamowienie` (art. 106f ust. 1
    # pkt 4), z polami w wariancie „Z” i numerem `NrWierszaZam` (patrz `faktury.fa3._zamowienie`).
    zaliczkowa = _tekst(fa, "f:RodzajFaktury") in ("ZAL", "KOR_ZAL")
    if zaliczkowa:
        wiersze = fa.findall("f:Zamowienie/f:ZamowienieWiersz", _NS)
        nr_wiersza, sufiks = "f:NrWierszaZam", "Z"
    else:
        wiersze = fa.findall("f:FaWiersz", _NS)
        nr_wiersza, sufiks = "f:NrWierszaFa", ""
    wiersze_posortowane = sorted(wiersze, key=lambda w: int(_tekst(w, nr_wiersza)))
    if len(wiersze_posortowane) != len(zalacznik_15_wierszy):
        raise ValueError(
            f"XML FA(3) ma {len(wiersze_posortowane)} pozycji, ale "
            f"zalacznik_15_wierszy ma {len(zalacznik_15_wierszy)} elementów — "
            "muszą się zgadzać 1:1 wg numeru wiersza."
        )
    pozycje = tuple(
        PozycjaFaktury(
            nazwa=_tekst(wiersz, f"f:P_7{sufiks}"),
            ilosc=Decimal(_tekst(wiersz, f"f:P_8B{sufiks}")),
            jm=_tekst(wiersz, f"f:P_8A{sufiks}"),
            cena_netto=Decimal(_tekst(wiersz, f"f:P_9A{sufiks}")),
            stawka_vat=_kod_stawki_z_linii(_tekst(wiersz, f"f:P_12{sufiks}")),
            zalacznik_15=zalacznik_15_wierszy[i],
            towar_zal15=None if towar_zal15_wierszy is None else towar_zal15_wierszy[i],
            stan_przed=_tekst_opcjonalny(wiersz, f"f:StanPrzed{sufiks}") == "1",
            oss=None if oss_wierszy is None else oss_wierszy[i],
        )
        for i, wiersz in enumerate(wiersze_posortowane)
    )

    # Zaliczki do rozliczenia nie są w XML jako pełne dane (tylko numery), więc biorą się z bazy.
    if _tekst(fa, "f:RodzajFaktury") in ("ROZ", "KOR_ROZ") and not rozliczone_zaliczki:
        raise ValueError(
            f"XML FA(3): {_tekst(fa, 'f:RodzajFaktury')} wymaga zaliczek do rozliczenia z bazy "
            "(`rozliczone_zaliczki`)."
        )
    # Wybory człowieka przy wystawieniu (np I, pośrednik, podstawa z art. 113) XML już niesie:
    # odtwarza się je z tych elementów, a nie z bazy, żeby stara faktura regenerowała się tak,
    # jak wysłano ją do KSeF.
    adnotacje = _wymagany(fa.find("f:Adnotacje", _NS), "Adnotacje")
    ma_np_i = any(p.stawka_vat == "np I" for p in pozycje)
    nabywca_rozlicza = (_tekst(adnotacje, "f:P_18") == "1") if ma_np_i else None
    vat_ue_posrednik = _tekst(adnotacje, "f:P_23") == "1"
    opisy = {
        _tekst(opis, "f:Klucz"): _tekst(opis, "f:Wartosc")
        for opis in fa.findall("f:DodatkowyOpis", _NS)
    }
    # Zwolnienie SME idzie w P_19C zamiast P_19A (fa3 nie pisze P_19A dla SME), więc podstawę
    # z P_19A czyta się tylko wtedy, gdy P_19C nie ma.
    sme = _zwolnienie_sme_z_fa(zwolnienie)
    metoda_kasowa = _tekst(adnotacje, "f:P_16") == "1"
    podstawa = _tekst(zwolnienie, "f:P_19A") if tryb_vat == "zwolniony_113" and sme is None else None
    # Znaczniki i Podmiot3 niesie tylko XML (bez migracji): program czyta je stąd, nie z bazy.
    jst = _znacznik_z_xml(podmiot2, "f:JST")
    gv = _znacznik_z_xml(podmiot2, "f:GV")
    podmiot3 = tuple(_podmiot3_z_xml(p) for p in root.findall("f:Podmiot3", _NS))
    # Sprzedaż OSS (oznaczona w bazie na pozycjach) dla konsumenta z UE: waluta i kurs nie są odtwarzane z XML,
    # więc faktura walutowa to odmowa, a nie PDF bez kursu.
    oss_sprzedaz = oss_wierszy is not None and any(oss is not None for oss in oss_wierszy)
    nabywca = _podmiot(podmiot2, nabywca=True, konsument_oss=oss_sprzedaz)
    if oss_sprzedaz and fa.find("f:FaWiersz/f:KursWaluty", _NS) is not None:
        raise ValueError(
            "XML FA(3): sprzedaż OSS w walucie obcej (KursWaluty). Program nie odtwarza waluty ani kursu z XML, "
            "więc takiej faktury nie odtwarza."
        )
    return DaneFaktury(
        metoda_kasowa=metoda_kasowa,
        numer=_tekst(fa, "f:P_2"),
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_sprzedazy,
        miejsce_wystawienia=_tekst(fa, "f:P_1M"),
        sprzedawca=_podmiot(podmiot1),
        nabywca=nabywca,
        tryb_vat=tryb_vat,
        pozycje=pozycje,
        termin_platnosci=termin_platnosci,
        usluga_budowlana=usluga_budowlana,
        # Sama obecność `OkresFa` nie rozstrzyga podstawy: ust. 3 i 4 niesie okres tak samo jak ust. 5 pkt 4.
        # Flagę podaje wołający (kolumna w bazie), a gdy jej nie ma, odtworzenie nie zgaduje ust. 5 pkt 4.
        usluga_art19a_5pkt4=usluga_art19a_5pkt4,
        usluga_art19a_ust3_4=usluga_art19a_ust3_4,
        okres_od=okres_od,
        okres_do=okres_do,
        usluga_okresowa=usluga_okresowa,
        dostawa_srodka_trwalego=dostawa_srodka_trwalego,
        potwierdzenie_wywozu=potwierdzenie_wywozu,
        rachunek_iban=rachunek_iban,
        rachunek_bank=rachunek_bank,
        korekta=_korekta_z_fa(
            fa,
            naleznosc_korygowanej=naleznosc_korygowanej,
            zalacznik_15_korygowanej=zalacznik_15_korygowanej,
        ),
        zaliczka=_zaliczka_z_fa(fa),
        faktura_do_paragonu=faktura_do_paragonu,
        rozliczone_zaliczki=rozliczone_zaliczki,
        nabywca_rozlicza_podatek=nabywca_rozlicza,
        vat_ue_posrednik=vat_ue_posrednik,
        vat_ue_ostatni=opisy.get(KLUCZ_NR_VAT_UE_OSTATNIEGO) if vat_ue_posrednik else None,
        zwolnienie_ust_9=podstawa == PODSTAWA_ZWOLNIENIA_UST_9,
        zwolnienie_sme_kraj=sme[0] if sme is not None else None,
        zwolnienie_sme_ex=sme[1] if sme is not None else None,
        jst=jst,
        gv=gv,
        podmiot3=podmiot3,
        sumy_zapisane=_sumy_zapisane_z_fa(fa) if sumy_zapisane_z_xml else None,
        waluta=waluta,
        kurs=kurs,
        kurs_pit=kurs_pit,
    )


def zaliczka_do_rozliczenia(conn: sqlite3.Connection, zaliczka_id: int) -> ZaliczkaRozliczana:
    """Zaliczka ZAL w postaci, z której ROZ ją odlicza (art. 106f ust. 3). Kwota to stan PO
    ostatniej korekcie: gdy zaliczkę przyjęto KOR_ZAL (co najwyżej jedna, patrz
    `uslugi.faktury._przygotuj_korekte`), jej `zaliczka` z XML korekty niesie `P_15ZK` + `P_15`.
    Bez korekty bierze się XML zaliczki. Numer i numer KSeF to numer ZAL: rozliczenie wskazuje
    fakturę zaliczkową, nie jej korektę (broszura FA(3), przykład 14)."""
    wiersz = conn.execute(
        "SELECT numer, nr_ksef FROM faktura_sprzedazy WHERE id = ? AND seria = 'ZAL'",
        (zaliczka_id,),
    ).fetchone()
    if wiersz is None:
        raise ValueError(f"Nie ma faktury zaliczkowej (ZAL) #{zaliczka_id}.")
    korekta = conn.execute(
        "SELECT id FROM faktura_sprzedazy WHERE koryguje_fakture_id = ? AND seria = 'FK' "
        "AND status IN ('wyslana', 'przyjeta', 'offline') ORDER BY id DESC LIMIT 1",
        (zaliczka_id,),
    ).fetchone()
    zrodlo = korekta[0] if korekta is not None else zaliczka_id
    zaliczka = odtworz_z_bazy(conn, zrodlo).zaliczka
    if zaliczka is None:
        raise ValueError(f"Zaliczka {wiersz[0]} nie ma treści zaliczki w XML.")
    return ZaliczkaRozliczana(numer=wiersz[0], nr_ksef=wiersz[1], zaliczka=zaliczka)


def zaliczki_rozliczenia_ids(conn: sqlite3.Connection, rozliczenie_id: int) -> tuple[int, ...]:
    """Id zaliczek rozliczonych fakturą ROZ albo KOR_ROZ, w kolejności wstawienia (`rowid`). Ta kolejność
    jest kolejnością `FakturaZaliczkowa` w XML tej faktury, z którego odtworzenie paruje wiersze. Korekta ROZ
    kopiuje zaliczki z tej samej kolejności, bo inaczej jej pary przestawiłyby się względem XML."""
    return tuple(
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT zaliczka_id FROM rozliczenie_zaliczki WHERE rozliczenie_id = ? ORDER BY rowid",
            (rozliczenie_id,),
        ).fetchall()
    )


def _zaliczki_rozliczone(
    conn: sqlite3.Connection, faktura_id: int, root: etree._Element
) -> tuple[ZaliczkaRozliczana, ...]:
    """Zaliczki, które rozlicza faktura `faktura_id` (ROZ, KOR_ROZ). Identyfikację każdej
    zaliczki (`NrKSeFFaZaliczkowej` albo `NrKSeFZN` z `NrFaZaliczkowej`) bierze z jej
    `FakturaZaliczkowa` w XML tej faktury, bo tak została wystawiona: zaliczka mogła dostać
    numer KSeF już po wystawieniu ROZ, a odtworzenie z bazy dałoby inny dokument. Z bazy idą
    tylko kwoty (`zaliczka_do_rozliczenia`). Pusta krotka dla pozostałych faktur.

    Pary wiążą się po kolejności wstawienia (`rowid`): `faktury.wystaw` zapisuje zaliczki
    w kolejności, w jakiej składa z nich `FakturaZaliczkowa`. Rozjazd liczby albo numeru
    to odmowa, nie zgadywanie."""
    wiersze = zaliczki_rozliczenia_ids(conn, faktura_id)
    elementy = root.findall("f:Fa/f:FakturaZaliczkowa", _NS)
    if len(wiersze) != len(elementy):
        raise ValueError(
            f"Faktura #{faktura_id} rozlicza {len(wiersze)} zaliczek w bazie, a XML niesie "
            f"{len(elementy)} FakturaZaliczkowa. Nie wiadomo, która zaliczka to która."
        )
    wynik: list[ZaliczkaRozliczana] = []
    for zaliczka_id, element in zip(wiersze, elementy):
        bazowa = zaliczka_do_rozliczenia(conn, zaliczka_id)
        nr_ksef = _tekst_opcjonalny(element, "f:NrKSeFFaZaliczkowej")
        if nr_ksef is None:
            if _tekst(element, "f:NrKSeFZN") != "1":
                raise ValueError(
                    f"FakturaZaliczkowa faktury #{faktura_id} nie niesie ani NrKSeFFaZaliczkowej, ani NrKSeFZN=1."
                )
            numer = _tekst(element, "f:NrFaZaliczkowej")
            if numer != bazowa.numer:
                raise ValueError(
                    f"XML faktury #{faktura_id} rozlicza zaliczkę {numer}, a w rozliczeniu jest {bazowa.numer}."
                )
        wynik.append(replace(bazowa, nr_ksef=nr_ksef))
    return tuple(wynik)


def _naleznosc_korygowanej_kor(
    conn: sqlite3.Connection, faktura_id: int, root: etree._Element
) -> tuple[Decimal | None, bool]:
    """Należność i załącznik nr 15 faktury korygowanej dla korekty FV (`RodzajFaktury=KOR`). Pusta para dla
    pozostałych faktur. P_18A korekty liczy się od należności CAŁEJ faktury po korekcie, a korekta niesie tylko zmienione
    wiersze, więc tę wartość bierze się z odtworzonej faktury korygowanej (`koryguje_fakture_id`), nie z XML korekty."""
    fa = root.find("f:Fa", _NS)
    if fa is None or _tekst(fa, "f:RodzajFaktury") != "KOR":
        return None, False
    wiersz = conn.execute(
        "SELECT koryguje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        raise ValueError(
            f"Korekta #{faktura_id} nie wskazuje faktury korygowanej w bazie, więc nie wiadomo, "
            "z jakiej należności liczy się P_18A."
        )
    korygowana = odtworz_z_bazy(conn, wiersz[0])
    return korygowana.brutto, any(p.zalacznik_15 for p in korygowana.pozycje)
def _kurs_z_bazy(
    faktura_id: int,
    waluta: str,
    kurs: str | None,
    tabela: str | None,
    data_publikacji: str | None,
    *,
    kpir: bool,
) -> KursNbp | None:
    """Kurs NBP faktury sprzedaży z kolumn `faktura_sprzedazy` (migracja 0065): `kpir=False` to kurs VAT, `kpir=True`
    to kurs KPiR. Faktura w PLN nie ma kursów, więc kolumny muszą być puste. Faktura obca bez kursu VAT to odmowa:
    XML niesie tylko `KursWaluty` bez tabeli i daty, a program nie zgaduje kursu. Kurs KPiR bywa dopisany później
    (`kursy.uzupelnij_kurs_sprzedazy`), więc jego brak daje `None`; `DaneFaktury` odmówi tylko tam, gdzie kurs już powinien być."""
    nazwa = "KPiR" if kpir else "VAT"
    if waluta == "PLN":
        if kurs is not None or tabela is not None or data_publikacji is not None:
            raise ValueError(
                f"Faktura sprzedaży #{faktura_id} jest w PLN, a w bazie ma kurs NBP do {nazwa}. "
                "Faktura w złotych kursu nie ma."
            )
        return None
    if kurs is None:
        if kpir:
            return None
        raise ValueError(
            f"Faktura sprzedaży #{faktura_id} w walucie {waluta} nie ma w bazie kursu NBP do VAT (kurs_nbp), "
            "więc nie ma czego odtworzyć KursWaluty."
        )
    if tabela is None or data_publikacji is None:
        raise ValueError(
            f"Faktura sprzedaży #{faktura_id} ma kurs NBP do {nazwa} bez tabeli albo daty publikacji w bazie."
        )
    return KursNbp(
        waluta=waluta,
        kurs=Decimal(kurs),
        tabela=tabela,
        data_publikacji=date.fromisoformat(data_publikacji),
    )


def odtworz_z_bazy(conn: sqlite3.Connection, faktura_id: int) -> DaneFaktury:
    """Odtwarza `DaneFaktury` faktury `faktura_id`, czytając jej XML z
    `faktura_sprzedazy.sciezka_xml` i uzupełniając to, czego XML nie
    niesie (`zalacznik_15` per pozycja — migracja 0011, `usluga_budowlana`
    — migracja 0017, znacznik FP `faktura_do_paragonu` — migracja 0141, waluta i kursy NBP — migracja 0065) z bazy."""
    conn.row_factory = sqlite3.Row
    naglowek = conn.execute(
        "SELECT sciezka_xml, usluga_budowlana, usluga_art19a_5pkt4, usluga_art19a_ust3_4, usluga_okresowa, dostawa_srodka_trwalego, "
        "potwierdzenie_wywozu, faktura_do_paragonu, "
        "rachunek_bankowy_iban, "
        "rachunek_bankowy_bank, regula_sum, waluta, kurs_nbp, tabela_nbp, data_publikacji_kursu, "
        "kurs_pit_nbp, tabela_pit_nbp, data_publikacji_pit_kursu FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if naglowek is None:
        raise ValueError(f"Nie ma faktury sprzedaży #{faktura_id}.")
    if naglowek["sciezka_xml"] is None:
        raise ValueError(
            f"Faktura sprzedaży #{faktura_id} nie ma jeszcze zapisanego XML "
            "(sciezka_xml jest pusta) — nie ma czego odtwarzać."
        )

    wiersze_pozycji = conn.execute(
        "SELECT zalacznik_15, towar_zal15, oss_rodzaj, oss_stawka_panstwa, oss_zrodlo_stawki FROM pozycja_faktury_sprzedazy "
        "WHERE faktura_id = ? ORDER BY lp",
        (faktura_id,),
    ).fetchall()
    zalacznik_15_wierszy = tuple(bool(w["zalacznik_15"]) for w in wiersze_pozycji)
    towar_zal15_wierszy = tuple(None if w["towar_zal15"] is None else bool(w["towar_zal15"]) for w in wiersze_pozycji)
    oss_wierszy = tuple(
        None
        if w["oss_rodzaj"] is None
        else OssPozycja(
            rodzaj=w["oss_rodzaj"],
            stawka_panstwa=None if w["oss_stawka_panstwa"] is None else Decimal(w["oss_stawka_panstwa"]),
            zrodlo=w["oss_zrodlo_stawki"],
        )
        for w in wiersze_pozycji
    )

    sciezka = Path(naglowek["sciezka_xml"])
    if not sciezka.is_file():
        raise ValueError(
            f"Plik XML faktury sprzedaży #{faktura_id} ({sciezka}) nie istnieje, "
            "więc nie ma z czego jej odtworzyć."
        )
    xml_bytes = sciezka.read_bytes()
    # Zaliczki rozliczone tym dokumentem (ROZ, KOR_ROZ): identyfikacja z ich XML, kwoty z bazy
    # (w stanie po korekcie KOR_ZAL, jeśli była, `zaliczka_do_rozliczenia`).
    zaliczki_rozliczane = _zaliczki_rozliczone(conn, faktura_id, etree.fromstring(xml_bytes))
    naleznosc_korygowanej, zalacznik_15_korygowanej = _naleznosc_korygowanej_kor(
        conn, faktura_id, etree.fromstring(xml_bytes)
    )
    return dane_z_fa3(
        xml_bytes,
        zalacznik_15_wierszy=zalacznik_15_wierszy,
        towar_zal15_wierszy=towar_zal15_wierszy,
        usluga_budowlana=bool(naglowek["usluga_budowlana"]),
        usluga_art19a_5pkt4=bool(naglowek["usluga_art19a_5pkt4"]),
        usluga_art19a_ust3_4=bool(naglowek["usluga_art19a_ust3_4"]),
        usluga_okresowa=bool(naglowek["usluga_okresowa"]),
        # NULL to brak odpowiedzi z przed migracji 0500 albo z formularza bez wyboru; nie zamieniamy go na „nie”.
        dostawa_srodka_trwalego=None if naglowek["dostawa_srodka_trwalego"] is None else bool(naglowek["dostawa_srodka_trwalego"]),
        potwierdzenie_wywozu=bool(naglowek["potwierdzenie_wywozu"]),
        oss_wierszy=oss_wierszy,
        rachunek_iban=naglowek["rachunek_bankowy_iban"],
        rachunek_bank=naglowek["rachunek_bankowy_bank"],
        faktura_do_paragonu=bool(naglowek["faktura_do_paragonu"]),
        rozliczone_zaliczki=zaliczki_rozliczane,
        # `regula_sum = 1`: dokument wystawiony przed migracją 0433, jego sumy są w XML.
        sumy_zapisane_z_xml=naglowek["regula_sum"] == 1,
        naleznosc_korygowanej=naleznosc_korygowanej,
        zalacznik_15_korygowanej=zalacznik_15_korygowanej,
        waluta=naglowek["waluta"],
        kurs=_kurs_z_bazy(
            faktura_id, naglowek["waluta"], naglowek["kurs_nbp"], naglowek["tabela_nbp"],
            naglowek["data_publikacji_kursu"], kpir=False,
        ),
        kurs_pit=_kurs_z_bazy(
            faktura_id, naglowek["waluta"], naglowek["kurs_pit_nbp"], naglowek["tabela_pit_nbp"],
            naglowek["data_publikacji_pit_kursu"], kpir=True,
        ),
    )


def zwolnienie_sme_z_bazy(conn: sqlite3.Connection, faktura_id: int) -> tuple[str, str] | None:
    """Państwo i numer EX zwolnienia SME z P_19C XML-u faktury, albo `None`, gdy faktura takiego
    zwolnienia nie niesie. Czyta ten sam dokument, który poszedł do KSeF, więc baza nie potrzebuje
    osobnej kolumny. Faktura bez zapisanego XML-u nie ma P_19C do odczytu, więc wynik to `None`."""
    wiersz = conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    if wiersz is None or not wiersz[0]:
        return None
    sciezka = Path(wiersz[0])
    if not sciezka.is_file():
        return None
    root = etree.fromstring(sciezka.read_bytes())
    zwolnienie = root.find("f:Fa/f:Adnotacje/f:Zwolnienie", _NS)
    if zwolnienie is None:
        return None
    return _zwolnienie_sme_z_fa(zwolnienie)


def termin_platnosci_z_xml(conn: sqlite3.Connection, faktura_id: int) -> date | None:
    """Termin płatności prosto z DOKUMENTU faktury (element FA(3)
    `Platnosc/TerminPlatnosci/Termin`), bez odtwarzania całych
    `DaneFaktury`.

    Raport rozrachunków (`bank.rozrachunki`) liczy dni po terminie od
    daty z faktury, więc czyta ją z dokumentu, a nie z zgadniętej
    liczby dni: faktura bez elementu dostaje `None` (raport wtedy
    odmawia liczby dni), a brak ścieżki w bazie, brak pliku albo
    niepoprawny XML to odmowa `ValueError` z powodem — w takim stanie
    nie ma czego liczyć i nie wolno podstawić wartości domyślnej."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None:
        raise ValueError(f"Nie ma faktury sprzedaży #{faktura_id}.")
    if wiersz["sciezka_xml"] is None:
        raise ValueError(
            f"Faktura sprzedaży #{faktura_id} nie ma zapisanego XML "
            "(sciezka_xml jest pusta), więc nie ma z czego przeczytać terminu."
        )
    opis = f"faktury sprzedaży #{faktura_id}"
    return _termin_z_fa(_platnosc_z_dokumentu(Path(wiersz["sciezka_xml"]), opis, "terminu"), opis)


def termin_platnosci_zakupu_z_xml(
    conn: sqlite3.Connection, faktura_zakupu_id: int
) -> date | None:
    """Termin płatności z DOKUMENTU faktury zakupu (KSeF, FA(3)) — ten sam
    odczyt co dla sprzedaży. Brak wiersza to `ValueError`; brak pliku XML albo jego ścieżki to
    `ZakupXmlError` (`faktury.zakup_bez_xml`), a plik, który nie czyta się jako FA(3), to `ZakupXmlError`
    (`faktury.zakup_xml_nieczytelny`). Brak elementu terminu to `None`, a wołający nie podstawia wtedy daty."""
    conn.row_factory = sqlite3.Row
    zakup = _zakup(conn, faktura_zakupu_id)
    return _termin_z_fa(
        _platnosc_zakupu(zakup, "jaki jest termin płatności"), f"faktury zakupu #{faktura_zakupu_id}"
    )


def nr_ksef_korygowanych_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> list[str | None]:
    """Numery KSeF faktur, które koryguje korekta zakupu: `NrKSeFFaKorygowanej` z każdego `DaneFaKorygowanej`
    w XML FA(3). Korekta zbiorcza ma ich kilka (schemat: 1..50000). Element `DaneFaKorygowanej` bez
    `NrKSeFFaKorygowanej` (faktura spoza KSeF) daje `None` na jego miejscu, a pusta lista znaczy brak
    wskazania faktury. Brak pliku XML (także pustej ścieżki) to `ZakupXmlError` z kodem `faktury.zakup_bez_xml`,
    plik, którego nie da się czytać jako FA(3), to `ZakupXmlError` z kodem `faktury.zakup_xml_nieczytelny`. Obie
    są `ValueError`, więc wołający łapiący `ValueError` dostają tę samą odmowę. Bez dokumentu program nie wie,
    które faktury koryguje, i ich nie zgaduje."""
    fa = _fa_zakupu(_zakup(conn, faktura_zakupu_id), "którą fakturę ta korekta koryguje")
    return [
        _tekst_opcjonalny(dane, "f:NrKSeFFaKorygowanej")
        for dane in fa.findall("f:DaneFaKorygowanej", _NS)
    ]


class ZaplataXml(NamedTuple):
    """Zapłata zapisana w dokumencie faktury zakupu. `calosc` to `Zaplacono` (całe brutto z datą),
    `False` to część z `ZaplataCzesciowa`."""

    data: date
    kwota: Decimal
    calosc: bool


def zaplaty_zakupu_z_xml(conn: sqlite3.Connection, faktura_zakupu_id: int, brutto: Decimal) -> list[ZaplataXml]:
    """Zapłaty zapisane w DOKUMENCIE faktury zakupu (KSeF, FA(3) `Platnosc`): `Zaplacono` z `DataZaplaty`
    (całe brutto z datą) albo `ZaplataCzesciowa` (kwota i data każdej części). Pusta lista, gdy dokument
    nie mówi o zapłacie. Brak pliku XML to `ZakupXmlError` (`faktury.zakup_bez_xml`), plik, którego nie da się
    czytać jako FA(3), to `ZakupXmlError` (`faktury.zakup_xml_nieczytelny`). `Zaplacono` bez daty albo znacznik
    częściowy bez części to zwykły `ValueError`: taki dokument nie dowodzi zapłaty."""
    conn.row_factory = sqlite3.Row
    fa = _platnosc_zakupu(_zakup(conn, faktura_zakupu_id), "czy i kiedy zapłacono")
    if _tekst_opcjonalny(fa, _SCIEZKA_ZAPLACONO) == "1":
        data = _tekst_opcjonalny(fa, _SCIEZKA_DATA_ZAPLATY)
        if data is None:
            raise ValueError(
                f"Faktura zakupu #{faktura_zakupu_id}: XML mówi 'zapłacono', ale nie podaje daty zapłaty."
            )
        return [ZaplataXml(date.fromisoformat(data), brutto, True)]
    if fa.find(_SCIEZKA_ZNACZNIK_CZESCIOWEJ, _NS) is None:
        return []
    czesci = fa.findall(_SCIEZKA_ZAPLATA_CZESCIOWA, _NS)
    if not czesci:
        raise ValueError(
            f"Faktura zakupu #{faktura_zakupu_id}: XML mówi o zapłacie częściowej, ale nie podaje żadnej części."
        )
    wynik: list[ZaplataXml] = []
    for czesc in czesci:
        kwota = _tekst_opcjonalny(czesc, "f:KwotaZaplatyCzesciowej")
        data = _tekst_opcjonalny(czesc, "f:DataZaplatyCzesciowej")
        if kwota is None or data is None:
            raise ValueError(
                f"Faktura zakupu #{faktura_zakupu_id}: część zapłaty bez kwoty albo daty w XML."
            )
        wynik.append(ZaplataXml(date.fromisoformat(data), Decimal(kwota), False))
    return wynik


def korygowane_zakupu_z_xml(conn: sqlite3.Connection, faktura_zakupu_id: int) -> list[str | None]:
    """Numery KSeF faktur korygowanych z XML faktury zakupu, po jednym na każdy `DaneFaKorygowanej`. `None` tam,
    gdzie XML nie podaje `NrKSeFFaKorygowanej` (korekta bez numeru KSeF). Pusta lista, gdy dokument nie jest
    korektą (KOR, KOR_ZAL, KOR_ROZ) albo nie ma pliku XML: wtedy powiązania nie ma i wołający pyta. Plik, który
    jest, ale nie czyta się jako FA(3), to `ZakupXmlError` z kodem `faktury.zakup_xml_nieczytelny`."""
    conn.row_factory = sqlite3.Row
    return korygowane_z_zakupu(_zakup(conn, faktura_zakupu_id))


def korygowane_z_zakupu(zakup: ZakupXml) -> list[str | None]:
    """To samo co `korygowane_zakupu_z_xml`, ale na kolumnach już odczytanych zbiorczo (`zakupy_xml`). Czyta sam plik,
    bez zapytań do bazy, więc wołający z wieloma fakturami nie robi zapytania na każdą."""
    if not zakup.sciezka_xml or not Path(zakup.sciezka_xml).is_file():
        return []
    fa = _fa_zakupu(zakup, "którą fakturę ta korekta koryguje")
    if _tekst_opcjonalny(fa, "f:RodzajFaktury") not in _RODZAJ_KOREKTY_Z_XML:
        return []
    return [
        _tekst_opcjonalny(dane, "f:NrKSeFFaKorygowanej")
        for dane in fa.findall("f:DaneFaKorygowanej", _NS)
    ]


class ZakupXml(NamedTuple):
    """Kolumny faktury zakupu potrzebne do odczytu XML: numer do komunikatów, pola, które mówią, co przywrócić,
    i rodzaj, po którym widać, czy to korekta."""

    numer: str
    zrodlo: str
    nr_ksef: str | None
    sciezka_xml: str | None
    rodzaj_faktury: str | None


#: Ile identyfikatorów wchodzi do jednego `IN (...)`: SQLite ogranicza liczbę parametrów zapytania.
_ROZMIAR_PORCJI = 500


def zakupy_xml(conn: sqlite3.Connection, faktura_zakupu_ids: Sequence[int]) -> dict[int, ZakupXml]:
    """Kolumny XML wskazanych faktur zakupu, po jednym zapytaniu na porcję identyfikatorów. Id, których nie ma w bazie,
    nie wchodzą do wyniku."""
    wynik: dict[int, ZakupXml] = {}
    for start in range(0, len(faktura_zakupu_ids), _ROZMIAR_PORCJI):
        porcja = tuple(faktura_zakupu_ids[start : start + _ROZMIAR_PORCJI])
        znaki = ", ".join("?" * len(porcja))
        for w in conn.execute(
            "SELECT id, numer_faktury, zrodlo, nr_ksef, sciezka_xml, rodzaj_faktury "
            f"FROM faktura_zakupu WHERE id IN ({znaki})",
            porcja,
        ).fetchall():
            wynik[int(w[0])] = ZakupXml(str(w[1]), str(w[2]), w[3], w[4], w[5])
    return wynik


def _zakup(conn: sqlite3.Connection, faktura_zakupu_id: int) -> ZakupXml:
    """Wiersz zakupu do odczytu XML. Brak wiersza to `ValueError`: nie ma faktury, o której można mówić."""
    wiersz = conn.execute(
        "SELECT numer_faktury, zrodlo, nr_ksef, sciezka_xml, rodzaj_faktury FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise ValueError(f"Nie ma faktury zakupu #{faktura_zakupu_id}.")
    return ZakupXml(str(wiersz[0]), str(wiersz[1]), wiersz[2], wiersz[3], wiersz[4])


def _brak_xml_zakupu(zakup: ZakupXml, cel: str) -> ZakupXmlError:
    """Odmowa: zakup nie ma pliku XML (ścieżka pusta albo plik zniknął), więc nie wiadomo, `cel`. Zakup z KSeF ma
    drogę wyjścia (przywrócenie pliku z własnej kopii katalogu faktur); zakup spoza KSeF nie ma XML z zasady."""
    sciezka = zakup.sciezka_xml or "ścieżka pusta"
    if zakup.zrodlo != "ksef":
        return ZakupXmlError(
            f"Zakup {zakup.numer} spoza KSeF nie ma pliku XML ({sciezka}), więc nie wiadomo, {cel}. "
            "Program nie zgaduje tej wartości.",
            kod="faktury.zakup_bez_xml",
        )
    return ZakupXmlError(
        f"Faktura zakupu {zakup.numer} z KSeF nie ma pliku XML ({sciezka}), więc nie wiadomo, {cel}. "
        "Program nie zgaduje.\n"
        "CO ZROBIĆ: przywróć ten plik XML z własnej kopii katalogu faktur pod ścieżkę zapisaną w bazie "
        "(`backup zrzut` kopiuje tylko bazę), potem ponów polecenie. Program nie ma polecenia, które pobierze "
        f"jedną fakturę ponownie: `ksef pull` pomija numery już znane (numer KSeF {zakup.nr_ksef}).",
        kod="faktury.zakup_bez_xml",
    )


def _nieczytelny_xml_zakupu(zakup: ZakupXml, przyczyna: str, cel: str) -> ZakupXmlError:
    """Odmowa: plik zakupu jest, ale nie czyta się jako FA(3). Droga to przywrócenie dobrej kopii, bo program
    nie naprawia cudzego dokumentu."""
    return ZakupXmlError(
        f"Plik XML faktury zakupu {zakup.numer} ({zakup.sciezka_xml}) {przyczyna}. "
        f"Nie wiadomo, {cel}, więc program nie zgaduje.\n"
        "CO ZROBIĆ: plik jest uszkodzony albo to nie FA(3) tego programu: przywróć go z własnej kopii katalogu "
        "faktur pod ścieżkę zapisaną w bazie (`backup zrzut` kopiuje tylko bazę), potem ponów polecenie.",
        kod="faktury.zakup_xml_nieczytelny",
    )


def _platnosc_zakupu(zakup: ZakupXml, cel: str) -> etree._Element:
    """Jak `_fa_zakupu`, ale tylko z `Platnosc` i z pamięcią odczytów. Termin i zapłaty czytają wyłącznie ten element,
    więc nie parsują całego XML przy każdym wywołaniu. Odmowy są te same co w `_fa_zakupu`."""
    if not zakup.sciezka_xml or not Path(zakup.sciezka_xml).is_file():
        raise _brak_xml_zakupu(zakup, cel)
    try:
        return _platnosc_z_pliku(Path(zakup.sciezka_xml))
    except ValueError as blad:
        raise _nieczytelny_xml_zakupu(zakup, str(blad), cel) from blad


def _fa_zakupu(zakup: ZakupXml, cel: str) -> etree._Element:
    """Element `Fa` z XML zakupu. Brak pliku to `ZakupXmlError` z kodem `faktury.zakup_bez_xml`, a plik, który nie
    czyta się jako FA(3), to `ZakupXmlError` z kodem `faktury.zakup_xml_nieczytelny`."""
    if not zakup.sciezka_xml or not Path(zakup.sciezka_xml).is_file():
        raise _brak_xml_zakupu(zakup, cel)
    try:
        return _fa_z_pliku(Path(zakup.sciezka_xml))
    except ValueError as blad:
        raise _nieczytelny_xml_zakupu(zakup, str(blad), cel) from blad


def _fa_z_pliku(sciezka: Path) -> etree._Element:
    """Element `Fa` z pliku FA(3). Zły XML i brak `Fa` to `ValueError` z przyczyną; wołający dokleja kontekst."""
    try:
        root = etree.fromstring(sciezka.read_bytes())
    except etree.XMLSyntaxError as blad:
        raise ValueError(f"nie jest poprawnym XML: {blad}") from blad
    fa = root.find("f:Fa", _NS)
    if fa is None:
        raise ValueError("nie ma elementu Fa, więc nie wygląda na FA(3) tego programu")
    return fa


def odpowiedz_p16_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool | None:
    """Odpowiedź o metodę kasową dostawcy z XML zakupu (`P_16`, art. 21 ust. 1 ustawy o VAT): `True` dla 1, `False`
    dla 2. `None`, gdy XML nie daje odpowiedzi: zakup spoza KSeF bez pliku, plik zniknął, nie czyta się jako FA(3)
    albo `P_16` ma inną wartość. Brak odpowiedzi to nie `False`: wołający nie zgaduje MK i zostaje przy dotychczasowym
    zachowaniu. Brak wiersza faktury to `ValueError`."""
    zakup = _zakup(conn, faktura_zakupu_id)
    if not zakup.sciezka_xml or not Path(zakup.sciezka_xml).is_file():
        return None
    try:
        fa = _fa_z_pliku(Path(zakup.sciezka_xml))
    except ValueError:
        return None
    return {"1": True, "2": False}.get(_tekst_opcjonalny(fa, _SCIEZKA_METODA_KASOWA) or "")


@lru_cache(maxsize=20000)
def _platnosc_z_pliku_pamiec(sciezka: str, st_ino: int, st_mtime_ns: int, st_size: int) -> etree._Element:
    """Mały element `Fa` z samym `Platnosc` z pliku FA(3). Klucz to ścieżka i metadane pliku: zamiana pliku (zapis
    atomowy daje nowy inode) trafia do odczytu od nowa. Wyjątek nie jest zapamiętywany, bo `lru_cache` go nie zapisuje."""
    fa = _fa_z_pliku(Path(sciezka))
    mala = etree.Element(fa.tag)
    platnosc = fa.find("f:Platnosc", _NS)
    if platnosc is not None:
        mala.append(copy.deepcopy(platnosc))
    return mala


def _platnosc_z_pliku(sciezka: Path) -> etree._Element:
    """`Platnosc` z pliku FA(3) przez pamięć `_platnosc_z_pliku_pamiec`. Zły XML i brak `Fa` to `ValueError` z przyczyną."""
    st = sciezka.stat()
    return _platnosc_z_pliku_pamiec(str(sciezka), st.st_ino, st.st_mtime_ns, st.st_size)


def _platnosc_z_dokumentu(sciezka: Path, opis: str, cel: str) -> etree._Element:
    """Element `Fa` z samym `Platnosc` z pliku FA(3) faktury sprzedaży. Brak pliku albo zły XML to `ValueError` z powodem."""
    if not sciezka.is_file():
        raise ValueError(
            f"Plik XML {opis} ({sciezka}) nie istnieje, "
            f"więc nie ma z czego przeczytać {cel}."
        )
    try:
        return _platnosc_z_pliku(sciezka)
    except ValueError as blad:
        raise ValueError(f"Plik XML {opis} ({sciezka}) {blad}") from blad


def data_wykonania_z_fa(fa: etree._Element) -> str | None:
    """Dzień dostawy albo wykonania z FA(3): `P_6`, a przy `OkresFa` jego koniec (`P_6_Do`). Brak obu to `None`.
    FA(3) wypełnia `P_6` tylko wtedy, gdy data różni się od daty wystawienia, więc `None` znaczy wykonanie w dniu
    wystawienia. Jeden parser dla pobierania z KSeF i dla odczytu kursu oraz okresu VAT zakupu."""
    p_6 = _tekst_opcjonalny(fa, "f:P_6")
    if p_6 is not None and p_6.strip():
        return p_6.strip()
    okres = fa.find("f:OkresFa", _NS)
    if okres is not None:
        koniec = _tekst_opcjonalny(okres, "f:P_6_Do")
        if koniec is not None and koniec.strip():
            return koniec.strip()
    return None


def data_wykonania_z_xml(xml_bytes: bytes) -> str | None:
    """`data_wykonania_z_fa` dla całego pliku z pobierania KSeF. Zepsuty XML albo brak `Fa` daje `None`; taka
    faktura idzie do kwarantanny przez XSD, a nie przez tę datę."""
    try:
        korzen = etree.fromstring(xml_bytes)
    except etree.XMLSyntaxError:
        return None
    fa = korzen.find("f:Fa", _NS)
    if fa is None:
        return None
    return data_wykonania_z_fa(fa)


def data_wykonania_zakupu_z_xml(conn: sqlite3.Connection, faktura_zakupu_id: int, cel: str) -> date | None:
    """Data wykonania zakupu z KSeF z jego pliku XML. Brak pliku to `ZakupXmlError` (`faktury.zakup_bez_xml`), plik,
    który nie czyta się jako FA(3), albo P_6 niebędący datą, to `ZakupXmlError` (`faktury.zakup_xml_nieczytelny`).
    `None`, gdy XML nie niesie ani P_6, ani OkresFa: wykonanie jest wtedy w dniu wystawienia."""
    zakup = _zakup(conn, faktura_zakupu_id)
    wartosc = data_wykonania_z_fa(_fa_zakupu(zakup, cel))
    if wartosc is None:
        return None
    try:
        return date.fromisoformat(wartosc)
    except ValueError as blad:
        raise _nieczytelny_xml_zakupu(zakup, f"ma datę wykonania {wartosc!r}, która nie jest datą", cel) from blad


def wymagaj_xml_zakupu_z_ksef(conn: sqlite3.Connection, faktura_zakupu_id: int, cel: str) -> None:
    """Zakup z KSeF bez czytelnego XML to odmowa: bez XML nie wiadomo, `cel`, więc program nie zgaduje. Brak pliku albo
    pusta ścieżka to `faktury.zakup_bez_xml`, plik, którego nie da się czytać jako FA(3), to
    `faktury.zakup_xml_nieczytelny`. Zakup spoza KSeF (`zrodlo = 'poza_ksef'`) nie ma XML z zasady i tu nie odmawia."""
    zakup = _zakup(conn, faktura_zakupu_id)
    if zakup.zrodlo == "ksef":
        _fa_zakupu(zakup, cel)


class ZakupXmlError(VatJpkError, ValueError):
    """XML faktury zakupu nie daje się odczytać: pliku nie ma (`faktury.zakup_bez_xml`) albo plik nie czyta się jako
    FA(3) (`faktury.zakup_xml_nieczytelny`). Kod mówi, który przypadek to był, a komunikat podaje drogę wyjścia.

    ValueError zostaje drugim korzeniem wprost: `kpir`, `podatki.vat_kasowy`, `uslugi.prognoza_gotowki` i
    `uslugi.korekty_vat` łapią ten odczyt przez `except ValueError`, więc ich zachowanie się nie zmienia.
    `uslugi.korekty_vat._termin_zakupu` nie odróżnia kodów: brak pliku i pusta ścieżka idą do wyjaśnień korekty
    art. 89b (`_BrakXmlZakupuError`), a plik nieczytelny to odmowa."""


class WieleTerminowError(ValueError):
    """Dokument FA(3) z kilkoma różnymi terminami płatności (raty). FA(3) nie podaje kwoty każdej raty,
    więc program nie wybiera jednego terminu i nie liczy 90 dni od pierwszego. `terminy` to daty rat, gdy da się je
    odczytać (pusta krotka, gdy nie); z nich wiadomo, w których okresach mija 90 dni od którejś raty."""

    def __init__(self, komunikat: str, terminy: tuple[date, ...] = ()) -> None:
        super().__init__(komunikat)
        self.terminy = terminy


def _termin_z_fa(fa: etree._Element, opis: str) -> date | None:
    """Wspólny odczyt `Platnosc/TerminPlatnosci/Termin` z elementu `Fa` FA(3). Brak elementu to `None`; kilka
    różnych dat to `WieleTerminowError`."""
    daty = {(element.text or "").strip() for element in fa.findall(_SCIEZKA_TERMINU, _NS)} - {""}
    if not daty:
        return None
    if len(daty) > 1:
        try:
            terminy = tuple(sorted(date.fromisoformat(d) for d in daty))
        except ValueError:
            terminy = ()
        raise WieleTerminowError(
            f"Dokument {opis} ma {len(daty)} różnych terminów płatności "
            f"({', '.join(sorted(daty))}), czyli raty. FA(3) nie podaje kwoty każdej raty, więc program "
            "nie wybiera jednego terminu. Rozlicz 90 dni ręcznie.",
            terminy=terminy,
        )
    return date.fromisoformat(daty.pop())


def _pierwsza_roznica(oryginal: bytes, odtworzony: bytes) -> str:
    """Pretty-printuje oba dokumenty WYŁĄCZNIE do diagnostyki (porównanie
    rozstrzygające w `sprawdz_odtworzenie` jest na surowych bajtach) i
    zwraca opis pierwszej różniącej się linii."""

    def _linie(xml_bytes: bytes) -> list[str]:
        drzewo = etree.fromstring(xml_bytes)
        ladny = etree.tostring(drzewo, pretty_print=True, encoding="unicode")
        return ladny.splitlines()

    linie_oryginalu = _linie(oryginal)
    linie_odtworzenia = _linie(odtworzony)
    for numer, (a, b) in enumerate(zip(linie_oryginalu, linie_odtworzenia), start=1):
        if a != b:
            return f"linia {numer} — oryginał: {a!r}, odtworzenie: {b!r}"
    if len(linie_oryginalu) != len(linie_odtworzenia):
        return (
            f"liczba linii różna po sformatowaniu — oryginał ma "
            f"{len(linie_oryginalu)}, odtworzenie {len(linie_odtworzenia)}"
        )
    return "dokumenty różnią się bajtowo mimo identycznego sformatowanego tekstu"


def sprawdz_odtworzenie(dane: DaneFaktury, xml_bytes: bytes) -> None:
    """Straż round-trip: serializuje `dane` z powrotem przez `buduj_fa3` i
    porównuje BAJT W BAJT z `xml_bytes`. Rzuca `FakturyError` z kodem
    `faktury.odtworzenie_niepewne` przy jakiejkolwiek różnicy — wywołujący nie dostaje „prawie
    identycznego" XML, tylko odmowę.

    `data_wytworzenia` do ponownej budowy jest odczytywana z
    `Naglowek/DataWytworzeniaFa` oryginału (nie z `datetime.now`) —
    inaczej porównanie nigdy by nie wyszło, bo `buduj_fa3` bez jawnej
    `data_wytworzenia` wstawia bieżący czas."""
    if dane.sumy_zapisane is not None:
        # Dokument sprzed migracji 0433 ma sumy w XML. Bieżąca reguła liczy je inaczej (ROZ, OSS), więc bajtowa
        # zgodność z nią nie jest miarą poprawności: źródłem sum jest sam XML. Straż dalej pilnuje dokumentów nowych.
        return
    root = etree.fromstring(xml_bytes)
    tekst_wytworzenia = _tekst(root, "f:Naglowek/f:DataWytworzeniaFa")
    data_wytworzenia = datetime.strptime(tekst_wytworzenia, _FORMAT_DATY_WYTWORZENIA)

    odtworzony_xml = buduj_fa3(dane, data_wytworzenia=data_wytworzenia)
    if odtworzony_xml == xml_bytes:
        return

    raise FakturyError(
        "Odtworzone DaneFaktury nie odbudowują oryginalnego XML bajt w bajt. "
        f"{_pierwsza_roznica(xml_bytes, odtworzony_xml)}", kod="faktury.odtworzenie_niepewne")
