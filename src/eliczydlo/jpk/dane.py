"""Zbieranie i wyliczanie danych okresu dla JPK_V7M z `rejestr_vat_*`
`jpk` jest CZYSTYM KONSUMENTEM —
czyta `rejestr_vat_sprzedaz`/`rejestr_vat_zakup`, nigdy nie pisze do nich
ani do `kpir_wpis`.

Mapowanie K_xx (ewidencja, `rejestr_vat`) -> P_xx (deklaracja) i wzory
wyliczeniowe P_37..P_62 wprost z adnotacji `JPK_V7M(3)_schemat.xsd`
(cytowane w docstringach niżej) — scenariusz ograniczony do sprzedaży i
zakupu krajowego, importu usług (K_27-K_30, migracja 0050), WNT i importu
towarów z art. 33a (K_23-K_26, K_42/K_43, rejestr nabyć `rejestr_vat.nabycie`),
bez marży i kas rejestrujących. Pola pozostałych procedur (P_11-P_36 poza
P_13/15/17/19/21-30, P_40-P_47 poza P_41/P_43) zawsze wychodzą zerowe/pominięte.
Dokumenty wewnętrzne (art. 7 ust. 2, art. 8 ust. 2 ustawy o VAT, migracja 0169)
wchodzą do K_15-K_20 jak sprzedaż."""

from __future__ import annotations

import calendar
import hashlib
import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from lxml import etree

from eliczydlo.bank.przelew_mpp import kwota_vat_w_opisie
from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury.model import prefiks_vat_ue
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import status_vat as kartoteka_vat
from eliczydlo.podatki import vat_kasowy
from eliczydlo.zlozenia.model import WARUNEK_JPK, WARUNEK_JPK_V7K

_ZERO = Decimal("0")
_ZLOTY = Decimal("1")

#: Kod odmowy, gdy P_39 nie jest znane (brak deklaracji za poprzedni okres i brak wpisu). Usługi łapią tylko ten kod.
KOD_BRAK_NADWYZKI_OTWARCIA = "jpk.brak_nadwyzki_otwarcia"
#: Kod odmowy, gdy obniżenie zobowiązania (art. 108d) liczy się z innego P_51 niż bieżący. Zestawienia pokazują wtedy VAT jako nieznany.
KOD_OBNIZENIE_NIEAKTUALNE = "jpk.obnizenie_nieaktualne"

#: Znacznik dowodu bez numeru KSeF w ewidencji: wybór `NrKSeF|OFF|BFK|DI` w schemacie JPK_V7M i V7K.
ZnacznikDowodu = Literal["OFF", "BFK", "DI"]


@dataclass(frozen=True)
class KorektyZakupu:
    """Korekty okresu, które zmieniają P_48 i ewidencję poza rejestrem (`rejestr_vat_*`).

    `wykluczone`: id `faktura_zakupu_id` zakupów tego okresu, których VAT nie wchodzi
    do P_48 ani do ewidencji. `dopisane`: id zakupów, których VAT wchodzi do P_48 tego okresu
    jako zbiorcza korekta K_44/K_45 (art. 91 ust. 7d), a nie jako wiersz faktury. Oba wylicza
    `uslugi.zwolnienie_vat.korekty_zakupu`; moduł JPK nie zna zasad utraty zwolnienia.

    `sprzedaz` i `zakup`: gotowe wiersze korekt tego okresu (ulga art. 89a, korekty art. 89b
    i art. 91 ust. 7a). Dopisywane za wierszami rejestru, z własnym numerem `Lp`, bo w
    ewidencji JPK korekta to osobny wiersz z kwotą ze znakiem minus (albo z K_44 do K_47)."""

    wykluczone: frozenset[int] = frozenset()
    dopisane: frozenset[int] = frozenset()
    sprzedaz: tuple[WierszSprzedazy, ...] = ()
    zakup: tuple[WierszZakupu, ...] = ()


BRAK_KOREKT = KorektyZakupu()

#: Zwrot nadwyżki (art. 87 ustawy o VAT) wybrany przy generowaniu, klucz jak w kolumnie
#: `zwrot_termin` deklaracji, a wartość to pole P_xx, które go oznacza w JPK. Termin 60 dni
#: (art. 87 ust. 5a zdanie drugie, zwrot na wniosek z zabezpieczeniem) nie ma pola w schemie
#: JPK_V7, więc nie jest tu wymieniony.
ZWROTY_NADWYZKI: dict[str, str] = {
    "rozliczeniowy-40": "P_560",
    "rozliczeniowy-25": "P_56",
    "vat-25": "P_55",
    "rozliczeniowy-180": "P_58",
}


def pole_deklaracji(kwota: Decimal) -> Decimal:
    """Kwota pola P_xx deklaracji w pełnych złotych: końcówki poniżej 50 gr
    pomija się, od 50 gr podwyższa; art. 63 § 1 Ordynacji podatkowej,
    t.j. Dz.U. 2026 poz. 622, i objaśnienia do wzoru JPK_VAT(3)
    (rozporządzenie Dz.U. 2019 poz. 1988, uwagi ogólne). Ewidencja (K_xx)
    zostaje w groszach."""
    return kwota.quantize(_ZLOTY, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class ZaplataMpp:
    """Faktura zakupu zapłacona (choćby częściowo) w mechanizmie podzielonej płatności. `vat_mpp` to suma
    kwot VAT z podpola `/VAT/` opisów wyciągu tej faktury, a nie kwota przelewu: przelew w MPP idzie brutto,
    a przy zapłacie częściowej kwota przelewu nie mówi, ile z niej to VAT. Komunikat przelewu wskazuje
    kwotę podatku, całość albo część (art. 108a ust. 3 ustawy o VAT). Udział to część VAT zapłacona w MPP,
    nie cała faktura (art. 108c ust. 2 ustawy o VAT: „faktur, które zostały zapłacone z zastosowaniem mechanizmu”)."""

    faktura_zakupu_id: int
    vat_mpp: Decimal
    #: VAT faktury w złotych, z tej samej jednostki co `vat_mpp` (dla faktury w walucie obcej z pól `P_14_xW` XML).
    vat_faktury: Decimal

    def czesc_vat(self, vat_wiersza: Decimal) -> Decimal:
        """Część K_41/K_43 wiersza zakupu zapłacona w MPP: `vat_wiersza` x (VAT z MPP, ale nie więcej niż VAT
        faktury) / VAT faktury. Mnożenie przed dzieleniem, żeby 230 zł z 2 300 zł dawało dokładnie 10 %."""
        if self.vat_faktury <= _ZERO:
            return _ZERO
        return vat_wiersza * min(self.vat_mpp, self.vat_faktury) / self.vat_faktury


@dataclass(frozen=True)
class WierszSprzedazy:
    lp: int
    nr_kontrahenta: str
    nazwa_kontrahenta: str
    dowod_sprzedazy: str
    data_wystawienia: str
    data_sprzedazy: str | None
    nr_ksef: str | None
    typ_dokumentu: str | None
    gtu: tuple[str, ...]
    tp: bool
    kwoty: dict[str, Decimal]  # {"k_19": Decimal, "k_20": Decimal, ...}
    #: Import usług (migracja 0050): `KodKrajuNadaniaTIN` usługodawcy z UE.
    kod_kraju_tin: str | None = None
    #: Oznaczenie procedury WSTO_EE (§ 10 ust. 4 pkt 2a rozporządzenia): WSTO/TBE zostające w ewidencji
    #: po polskiej stawce (`rejestr_vat.model`, kolumna `wsto_ee`).
    wsto_ee: bool = False
    #: Znacznik dowodu bez numeru KSeF: OFF to faktura z art. 106nf, BFK faktura spoza KSeF,
    #: DI dowód inny niż faktura. `None` tylko przy numerze KSeF; bez znacznika i bez numeru
    #: generator odmawia, bo nie zgaduje.
    znacznik: ZnacznikDowodu | None = None
    #: Korekta z ulgi na złe długi (art. 89a ust. 1): data upływu terminu płatności z faktury, czyli
    #: `TerminPlatnosci` wiersza korekty. Pusta w zwykłym wierszu sprzedaży.
    termin_platnosci: str | None = None
    #: Korekta z zapłaty po złożeniu deklaracji (art. 89a ust. 4): dzień zapłaty, czyli `DataZaplaty`.
    data_zaplaty: str | None = None
    #: Faktura sprzedaży, z której pochodzi wiersz (krajowy, WDT/eksport, część kasowa); `None` bez faktury (RO, WEW).
    faktura_sprzedazy_id: int | None = None


@dataclass(frozen=True)
class WierszZakupu:
    lp: int
    nr_dostawcy: str | None
    nazwa_dostawcy: str
    dowod_zakupu: str
    data_zakupu: str
    data_wplywu: str | None
    nr_ksef: str | None
    dokument_zakupu: str | None
    imp: bool
    srodek_trwaly: bool
    kwoty: dict[str, Decimal]  # {"k_42": Decimal, "k_43": Decimal} albo {"k_40":..., "k_41":...}
    kod_kraju_tin: str | None = None
    #: Znacznik dowodu bez numeru KSeF (patrz `WierszSprzedazy.znacznik`).
    znacznik: ZnacznikDowodu | None = None
    #: Faktura zakupu, z której pochodzi wiersz (`None` dla nabyć i części kasowych bez faktury).
    faktura_zakupu_id: int | None = None


@dataclass(frozen=True)
class DaneOkresuJPK:
    okres: str
    sprzedaz: tuple[WierszSprzedazy, ...]
    zakup: tuple[WierszZakupu, ...]
    #: P_39 (nadwyżka z poprzedniej deklaracji). `None`, gdy program jej nie zna. Wtedy `p_39_powod` mówi dlaczego,
    #: a każdy odczyt kwoty zależnej od P_39 odmawia tym powodem (`p_39`). Zera zastępczego nie ma.
    p_39_nadwyzka_z_poprzedniej: Decimal | None
    #: `CelZlozenia` (P_7): 1 = złożenie pierwotne, 2 = korekta okresu, za który
    #: istnieje złożenie przyjęte przez urząd (`zbierz` ustala to z `v_zlozenie`).
    cel_zlozenia: int = 1
    #: Powód, dla którego P_39 nie jest znane (pusty napis, gdy jest znane). Ten sam komunikat, który
    #: niosłaby odmowa przy zbieraniu.
    p_39_powod: str = ""
    #: Wybrany zwrot nadwyżki (klucz z `ZWROTY_NADWYZKI`) albo None: bez wyboru nadwyżka
    #: idzie do przeniesienia (P_62), a z wyborem cała nadwyżka z P_53 idzie do zwrotu (P_54).
    zwrot_termin: str | None = None
    #: Pozycje poza JPK: dostawy WDT albo eksportu, które wchodzą do tego okresu ze stawką krajową, a stawki nie ma
    #: albo nie jest potwierdzona, z powodem i komendą naprawy.
    odmowy_pozycji: tuple[str, ...] = ()
    #: Uwagi informacyjne o dostawach WDT z przemieszczenia: brak dowodu wywozu w miesiącu obowiązku, dowód po terminie
    #: (korekta z art. 42 ust. 12a) albo dostawa, która z tego okresu wypada. Nie blokują pliku.
    uwagi_pozycji: tuple[str, ...] = ()
    #: Faktury zakupu z zapłatą w mechanizmie podzielonej płatności (`wyciag_pozycja.zaplata_mpp = 1`),
    #: z VAT przelanym w MPP (podpole `/VAT/` opisu wyciągu). Z nich liczy się udział w podatku naliczonym
    #: (art. 108c ust. 2 ustawy o VAT).
    zaplacone_mpp: tuple[ZaplataMpp, ...] = ()
    #: Faktury zakupu, których zapłata nie rozstrzyga progu: bez oznaczenia MPP (`zaplata_mpp IS NULL`) albo
    #: oznaczona MPP bez podpola `/VAT/` albo faktura w walucie obcej bez VAT w złotych, więc nie wiadomo, ile VAT
    #: poszło w MPP. Dolna granica ich nie liczy,
    #: górna liczy cały VAT. Dopóki takie są w okresie, program nie orzeka o progu 95 %, chyba że wynik
    #: i tak jest jednoznaczny (żadnej odpowiedzi nie zgaduje).
    zakupy_bez_znacznika_mpp: tuple[int, ...] = ()
    #: Zapłata podatku z rachunku VAT przed terminem za ten okres (art. 108d): pole P_67 deklaracji.
    obnizenie_108d: bool = False
    #: VAT zakupów dopisanych do P_48 po decyzji (art. 91 ust. 7d) jako pary (id faktury zakupu, VAT). Wchodzą
    #: zbiorczo w K_44/K_45, a udział MPP (art. 108c ust. 2) liczy je jak zakup, z którego pochodzą.
    korekty_vat_zakupu: tuple[tuple[int, Decimal], ...] = ()

    # --- Ewidencja: sumy per K_xx (SprzedazCtrl/ZakupCtrl) ---

    @property
    def _sprzedaz_w_deklaracji(self) -> tuple[WierszSprzedazy, ...]:
        """Wiersze sprzedaży wchodzące do sum deklaracji. Faktura do paragonu (TypDokumentu FP)
        dokumentuje sprzedaż już ujętą w raporcie kasy RO, więc jej kwot nie dolicza się drugi raz.
        Wiersz zostaje w ewidencji (LiczbaWierszySprzedazy), ale nie w sumach K_ i P_."""
        return tuple(w for w in self.sprzedaz if w.typ_dokumentu != "FP")

    @property
    def k_10(self) -> Decimal:
        return sum((w.kwoty.get("k_10", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_13(self) -> Decimal:
        return sum((w.kwoty.get("k_13", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_15(self) -> Decimal:
        return sum((w.kwoty.get("k_15", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_16(self) -> Decimal:
        return sum((w.kwoty.get("k_16", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_17(self) -> Decimal:
        return sum((w.kwoty.get("k_17", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_18(self) -> Decimal:
        return sum((w.kwoty.get("k_18", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_19(self) -> Decimal:
        return sum((w.kwoty.get("k_19", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_20(self) -> Decimal:
        return sum((w.kwoty.get("k_20", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_11(self) -> Decimal:
        return sum((w.kwoty.get("k_11", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_12(self) -> Decimal:
        return sum((w.kwoty.get("k_12", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_21(self) -> Decimal:
        return sum((w.kwoty.get("k_21", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_22(self) -> Decimal:
        return sum((w.kwoty.get("k_22", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_23(self) -> Decimal:
        return sum((w.kwoty.get("k_23", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_24(self) -> Decimal:
        return sum((w.kwoty.get("k_24", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_25(self) -> Decimal:
        return sum((w.kwoty.get("k_25", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_26(self) -> Decimal:
        return sum((w.kwoty.get("k_26", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_27(self) -> Decimal:
        return sum((w.kwoty.get("k_27", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_28(self) -> Decimal:
        return sum((w.kwoty.get("k_28", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_29(self) -> Decimal:
        return sum((w.kwoty.get("k_29", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_30(self) -> Decimal:
        return sum((w.kwoty.get("k_30", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_31(self) -> Decimal:
        return sum((w.kwoty.get("k_31", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_32(self) -> Decimal:
        return sum((w.kwoty.get("k_32", _ZERO) for w in self._sprzedaz_w_deklaracji), _ZERO)

    @property
    def k_33(self) -> Decimal:
        """K_33: podatek należny od spisu z natury na dzień zakończenia działalności (art. 14 ust. 5 ustawy o VAT).
        Niesie go wiersz WEW ewidencji (`_spis_zaprzestania`), więc suma idzie po wszystkich wierszach sprzedaży."""
        return sum((w.kwoty.get("k_33", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def p_33(self) -> Decimal:
        """P_33 („Wysokość podatku należnego od towarów objętych spisem”) w pełnych złotych."""
        return pole_deklaracji(self.k_33)

    @property
    def podatek_nalezny(self) -> Decimal:
        """SprzedazCtrl/PodatekNalezny — "suma kwot z K_16, K_18, K_20, K_24,
        K_26, K_28, K_30, K_32, K_33 i K_34 pomniejszona o kwotę z K_35, K_36 i
        K_360" — u nas K_16+K_18+K_20+K_24+K_26+K_28+K_30+K_32+K_33 (WNT, import art. 33a,
        import usług i dostawa z art. 17 ust. 1 pkt 5, spis z natury), reszta zawsze 0."""
        return (
            self.k_16 + self.k_18 + self.k_20 + self.k_24 + self.k_26 + self.k_28 + self.k_30 + self.k_32
            + self.k_33
        )

    # --- Zakup ---

    @property
    def k_40(self) -> Decimal:
        return sum((w.kwoty.get("k_40", _ZERO) for w in self.zakup), _ZERO)

    @property
    def k_41(self) -> Decimal:
        return sum((w.kwoty.get("k_41", _ZERO) for w in self.zakup), _ZERO)

    @property
    def k_42(self) -> Decimal:
        return sum((w.kwoty.get("k_42", _ZERO) for w in self.zakup), _ZERO)

    @property
    def k_43(self) -> Decimal:
        return sum((w.kwoty.get("k_43", _ZERO) for w in self.zakup), _ZERO)

    @property
    def vat_naliczony_zaplacony_mpp(self) -> Decimal:
        """Podatek naliczony z zakupów zapłaconych w MPP: K_41 i K_43 wiersza, w części zapłaconej w MPP
        (`ZaplataMpp.czesc_vat`). Licznik udziału z art. 108c ust. 2 ustawy o VAT."""
        zaplaty = {z.faktura_zakupu_id: z for z in self.zaplacone_mpp}
        return sum(
            (
                zaplaty[w.faktura_zakupu_id].czesc_vat(w.kwoty.get("k_41", _ZERO) + w.kwoty.get("k_43", _ZERO))
                for w in self.zakup
                if w.faktura_zakupu_id in zaplaty
            ),
            _ZERO,
        ) + sum(
            (zaplaty[fid].czesc_vat(vat) for fid, vat in self.korekty_vat_zakupu if fid in zaplaty),
            _ZERO,
        )

    @property
    def vat_naliczony_zaplacony_mpp_najwyzej(self) -> Decimal:
        """Największy możliwy licznik udziału z art. 108c ust. 2: faktura z zapłatą bez oznaczenia MPP
        liczy się całym K_41 i K_43, bo ta zapłata mogła być w MPP. Dolna granica to
        `vat_naliczony_zaplacony_mpp`; różnica między nimi to VAT z zapłat bez znacznika."""
        zaplaty = {z.faktura_zakupu_id: z for z in self.zaplacone_mpp}
        bez = set(self.zakupy_bez_znacznika_mpp)
        suma = _ZERO
        pary = [
            (w.faktura_zakupu_id, w.kwoty.get("k_41", _ZERO) + w.kwoty.get("k_43", _ZERO)) for w in self.zakup
        ] + list(self.korekty_vat_zakupu)
        for fid, vat in pary:
            if fid in bez:
                suma += vat
            elif fid in zaplaty:
                suma += zaplaty[fid].czesc_vat(vat)
        return suma

    @property
    def faktury_mpp_nierozstrzygniete(self) -> tuple[int, ...]:
        """Faktury zakupu okresu z zapłatą bez oznaczenia MPP. Ich udziału nie da się orzec."""
        bez = set(self.zakupy_bez_znacznika_mpp)
        # Tylko wiersze wnoszące VAT do K_41 albo K_43. Wiersz K_44 do K_47 (korekta) nie ma udziału w MPP, więc licznik nie
        # może go zliczać jako nierozstrzygniętej zapłaty.
        ids = [w.faktura_zakupu_id for w in self.zakup if "k_41" in w.kwoty or "k_43" in w.kwoty]
        ids += [fid for fid, _ in self.korekty_vat_zakupu]
        return tuple(sorted({fid for fid in ids if fid in bez}))

    @property
    def k_44(self) -> Decimal:
        return sum((w.kwoty.get("k_44", _ZERO) for w in self.zakup), _ZERO)

    @property
    def k_45(self) -> Decimal:
        return sum((w.kwoty.get("k_45", _ZERO) for w in self.zakup), _ZERO)

    @property
    def k_46(self) -> Decimal:
        return sum((w.kwoty.get("k_46", _ZERO) for w in self.zakup), _ZERO)

    @property
    def k_47(self) -> Decimal:
        return sum((w.kwoty.get("k_47", _ZERO) for w in self.zakup), _ZERO)

    @property
    def podatek_naliczony(self) -> Decimal:
        """ZakupCtrl/PodatekNaliczony — suma K_41, K_43 i K_44-K_47 (korekty art. 89b,
        art. 91 ust. 7a z wierszy korekt okresu)."""
        return self.k_41 + self.k_43 + self.k_44 + self.k_45 + self.k_46 + self.k_47

    # --- Deklaracja: P_10..P_69 (tylko pola relevantne dla naszego
    # scenariusza — sprzedaż/zakup wyłącznie krajowe) ---
    #
    # Pola P_xx odpowiadające K_xx to sumy ewidencji zaokrąglone do złotego
    # (`pole_deklaracji`). Pola łączne P_37, P_38 i P_48 to według XSD i
    # objaśnień rozporządzenia o JPK_VAT(3) (Dz.U. 2019 poz. 1988, uwagi
    # ogólne) „Suma kwot z P_...”,
    # czyli suma TYCH zaokrąglonych pól, a P_51 = P_38 - P_48. Zaokrąglenie
    # groszowej sumy ewidencji dawałoby np. P_37 4599 przy polach 3000 + 60 + 1540
    # i P_51 688 przy P_38 1226 i P_48 539.

    @property
    def p_37_suma_podstaw(self) -> Decimal:
        """"Łączna wysokość podstawy opodatkowania. Suma kwot z P_10, P_11,
        P_13, P_15, P_17, P_19, P_21, P_22, P_23, P_25, P_27, P_29, P_31"
        — u nas P_10(=k_10)+P_11(=k_11)+P_13(=k_13)+P_15(=k_15)+P_17(=k_17)
        +P_19(=k_19)+P_21(=k_21)+P_22(=k_22)+P_23(=k_23)+P_25(=k_25)+P_27(=k_27)
        +P_29(=k_29) (import usług) i P_31(=k_31) (dostawa z art. 17 ust. 1 pkt 5), reszta zawsze 0.
        Każde pole w pełnych złotych."""
        return sum(
            (
                pole_deklaracji(k)
                for k in (
                    self.k_10, self.k_11, self.k_13, self.k_15, self.k_17, self.k_19,
                    self.k_21, self.k_22, self.k_23, self.k_25, self.k_27, self.k_29, self.k_31,
                )
            ),
            _ZERO,
        )

    @property
    def p_38_podatek_nalezny(self) -> Decimal:
        """"Łączna wysokość podatku należnego. Suma kwot z P_16, P_18, P_20,
        [...] pomniejszona o kwotę z P_35, P_36 i P_360" — u nas suma
        P_16(=k_16)+P_18(=k_18)+P_20(=k_20)+P_24(=k_24)+P_26(=k_26)+P_28(=k_28)
        +P_30(=k_30)+P_32(=k_32)+P_33(=k_33), reszta zawsze 0. Każde pole w pełnych złotych."""
        return sum(
            (
                pole_deklaracji(k)
                for k in (
                    self.k_16, self.k_18, self.k_20, self.k_24, self.k_26, self.k_28, self.k_30, self.k_32,
                    self.k_33,
                )
            ),
            _ZERO,
        )

    @property
    def p_44(self) -> Decimal:
        return pole_deklaracji(self.k_44)

    @property
    def p_45(self) -> Decimal:
        return pole_deklaracji(self.k_45)

    @property
    def p_46(self) -> Decimal:
        return pole_deklaracji(self.k_46)

    @property
    def p_47(self) -> Decimal:
        return pole_deklaracji(self.k_47)

    def _blad_p_39(self) -> NieprawidloweDaneError:
        return NieprawidloweDaneError(self.p_39_powod, kod=KOD_BRAK_NADWYZKI_OTWARCIA)

    def wymagaj_p_39(self) -> None:
        """Odmowa, gdy P_39 nieznane. Generator deklaracji woła to przed utworzeniem pliku i zapisem do bazy."""
        if self.p_39_nadwyzka_z_poprzedniej is None:
            raise self._blad_p_39()

    @property
    def p_39(self) -> Decimal:
        """P_39 pliku. Gdy nieznane, odczyt odmawia powodem z `p_39_powod`, a nie zwraca zera."""
        if self.p_39_nadwyzka_z_poprzedniej is None:
            raise self._blad_p_39()
        return self.p_39_nadwyzka_z_poprzedniej

    @property
    def podatek_naliczony_okresu(self) -> Decimal:
        """Podatek naliczony samego okresu, bez P_39: K_41 i K_43 do K_47, każde pole w pełnych złotych, sumowane
        po zaokrągleniu. Nie zależy od P_39, więc nieznana nadwyżka jej nie blokuje. Ewidencja miesiąca
        kwartalnika pokazuje tę kwotę, bo nadwyżka z poprzedniego kwartału do miesiąca nie należy."""
        return sum(
            (
                pole_deklaracji(k)
                for k in (self.k_41, self.k_43, self.k_44, self.k_45, self.k_46, self.k_47)
            ),
            _ZERO,
        )

    @property
    def p_48_podatek_naliczony(self) -> Decimal:
        """"Suma kwot z P_39, P_41, P_43, P_44, P_45, P_46 i P_47" — P_39 w pełnych złotych plus
        `podatek_naliczony_okresu`, czyli każde pole zaokrąglone przed sumowaniem, jak pozostałe pola sumowe."""
        return pole_deklaracji(self.p_39) + self.podatek_naliczony_okresu

    @property
    def p_51_do_zaplaty(self) -> Decimal:
        """"Jeżeli różnica kwot pomiędzy P_38 i P_48 jest większa od 0,
        wówczas P_51 = P_38 - P_48 - P_49 - P_50, w przeciwnym wypadku
        należy wykazać 0." — P_49/P_50 (kasy rejestrujące/zaniechanie
        poboru) zawsze 0 w tym programie."""
        roznica = self.p_38_podatek_nalezny - self.p_48_podatek_naliczony
        return roznica if roznica > _ZERO else _ZERO

    @property
    def p_53_nadwyzka_naliczonego(self) -> Decimal:
        """"Jeżeli P_51 > 0 to P_53 = 0 w przeciwnym wypadku jeżeli
        (P_48 + P_49 + P_50 + P_52) – P_38 > 0 to P_53 = P_48 - P_38 + P_49
        + P_50 + P_52 w pozostałych przypadkach P_53 = 0." — P_49/P_50/P_52
        zawsze 0."""
        if self.p_51_do_zaplaty > _ZERO:
            return _ZERO
        roznica = self.p_48_podatek_naliczony - self.p_38_podatek_nalezny
        return roznica if roznica > _ZERO else _ZERO

    @property
    def p_54_zwrot(self) -> Decimal:
        """P_54: nadwyżka z P_53 do zwrotu. Zwrot wymaga wyboru przy generowaniu i całej
        nadwyżki (rozmiar zwrotu tylko w części nie jest tu obsługiwany). Bez wyboru 0."""
        if self.zwrot_termin is None:
            return _ZERO
        return self.p_53_nadwyzka_naliczonego

    @property
    def p_62_do_przeniesienia(self) -> Decimal:
        """"Od kwoty wykazanej w P_53 należy odjąć kwotę z P_54." — to, co zostało po
        zwrocie, idzie do przeniesienia na kolejny okres (P_39 następnej deklaracji)."""
        return self.p_53_nadwyzka_naliczonego - self.p_54_zwrot

    @property
    def _korekty_89a_ulgi(self) -> tuple[WierszSprzedazy, ...]:
        """Wiersze ulgi z art. 89a ust. 1 tego okresu (z `TerminPlatnosci`). Zwrot z zapłaty (ust. 4)
        nie ma terminu i do P_68/P_69 nie wchodzi."""
        return tuple(w for w in self._sprzedaz_w_deklaracji if w.termin_platnosci is not None)

    @property
    def korekty_89a_w_okresie(self) -> bool:
        return bool(self._korekty_89a_ulgi)

    @property
    def p_68_korekta_podstawy(self) -> Decimal:
        """Wysokość korekty podstawy opodatkowania z ulgi (art. 89a ust. 1): suma podstaw K_15, K_17 i K_19
        wierszy ulgi, ze znakiem minus, w pełnych złotych."""
        return pole_deklaracji(
            sum(
                (w.kwoty.get(k, _ZERO) for w in self._korekty_89a_ulgi for k in ("k_15", "k_17", "k_19")),
                _ZERO,
            )
        )

    @property
    def p_69_korekta_podatku(self) -> Decimal:
        """Wysokość korekty podatku należnego z ulgi (art. 89a ust. 1): suma K_16, K_18 i K_20 wierszy
        ulgi, ze znakiem minus, w pełnych złotych."""
        return pole_deklaracji(
            sum(
                (w.kwoty.get(k, _ZERO) for w in self._korekty_89a_ulgi for k in ("k_16", "k_18", "k_20")),
                _ZERO,
            )
        )


def _dec(wartosc: object) -> Decimal:
    if wartosc is None:
        return _ZERO
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def _sprawdz_mk_zakupu(conn: sqlite3.Connection, w: Mapping[str, Any], okres: str, uwagi: list[str]) -> None:
    """Zakup od dostawcy na metodzie kasowej (`P_16` = 1 w XML) niesie DokumentZakupu MK. Wiersz bez MK za `okres`:
    gdy da się go naprawić poleceniem `korekty-vat mk uzupelnij`, JPK odmawia i podaje to polecenie. Gdy naprawy nie ma
    (okres złożony albo w drodze, waluta obca, wycofany), JPK idzie dalej jak dotąd, a wiersz trafia do `uwagi`, żeby
    człowiek go rozliczył poza programem. Program nie zgaduje MK. XML czyta się tylko dla wierszy budowanego okresu."""
    if w["dokument_zakupu"] is not None:
        return
    faktura_id = int(w["faktura_zakupu_id"])
    if faktury_odtworz.odpowiedz_p16_zakupu(conn, faktura_id) is not True:
        return
    powod = rv_model.powod_braku_naprawy_mk(conn, faktura_id, okres)
    if powod is None:
        raise NieprawidloweDaneError(
            f"Zakup {w['dowod_zakupu']} (faktura zakupu id={faktura_id}) jest od dostawcy na metodzie kasowej "
            f"(P_16 = 1 w XML), a wiersz rejestru nie ma DokumentZakupu MK, więc JPK za {okres} nie powstaje. "
            f"Popraw: `korekty-vat mk uzupelnij --faktura-zakup {faktura_id}`. Polecenie wpisuje metodę kasową i MK; "
            "kwoty, prawo do odliczenia i wpis KPiR zostają. Potem ponów JPK.",
            kod="jpk.zakup_bez_mk",
        )
    uwagi.append(
        f"Zakup {w['dowod_zakupu']} (faktura zakupu id={faktura_id}) jest od dostawcy na metodzie kasowej "
        f"(P_16 = 1 w XML), a wiersz nie ma DokumentZakupu MK. Tego nie poprawi program: {powod}. Wiersz idzie do "
        "JPK jak dotąd; korektę rozlicza człowiek poza programem."
    )


def _kwoty_zakupu(conn: sqlite3.Connection, w: sqlite3.Row) -> dict[str, Decimal]:
    """K_40-K_43 wiersza rejestru zakupu. Zakup `brak` nie ma kwot w rejestrze, a wchodzi do JPK
    tylko dopisany do P_48 po decyzji (art. 91 ust. 7d): wtedy netto i VAT biorą się z faktury
    w złotych, jak przy `pelne`. Faktura VAT RR bierze stan po korektach, bo wiersz faktury zostaje
    z wystawienia."""
    if w["prawo_do_odliczenia"] != "brak":
        return {k: _dec(w[k]) for k in _KOLUMNY_ZAKUP_K if w[k] is not None}
    if w["f_waluta"] != "PLN":
        raise NieprawidloweDaneError(
            f"Zakup {w['dowod_zakupu']} w walucie {w['f_waluta']} bez prawa do odliczenia nie ma złotowego VAT "
            "w programie, więc JPK za ten okres nie powstaje. Ustaw prawo do odliczenia jawnie.",
            kod="jpk.zakup_bez_prawa_waluta",
        )
    grosz = Decimal("0.01")
    stan = rv_model.stan_rr_zakupu(conn, w["faktura_zakupu_id"])
    if stan is not None:
        netto, vat = stan.netto, stan.zwrot
    else:
        netto, vat = _dec(w["f_netto"]), _dec(w["f_vat"])
    netto = netto.quantize(grosz, rounding=ROUND_HALF_UP)
    vat = vat.quantize(grosz, rounding=ROUND_HALF_UP)
    if w["srodek_trwaly"]:
        return {"k_40": netto, "k_41": vat}
    return {"k_42": netto, "k_43": vat}


#: K_12 (art. 100 ust. 1 pkt 4) jest pozycją „w tym” względem K_11 (wniosek z sumy P_37,
#: do potwierdzenia objaśnieniami MF): P_37 i podgląd
#: sumują K_11, a nie K_12 (XSD: P_37 = suma P_10, P_11, P_13, … bez P_12).
_KOLUMNY_SPRZEDAZ_K = (
    "k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20",
    "k_21", "k_22",
)
_KOLUMNY_IMPORT_USLUG_K = ("k_27", "k_28", "k_29", "k_30")
_KOLUMNY_ART17_K = ("k_31", "k_32")
_KOLUMNY_WEWNETRZNE_K = ("k_15", "k_16", "k_17", "k_18", "k_19", "k_20")
#: Kolumny K_xx raportu kasy (RO). Zwolniona (K_10) i 0 % (K_13) to też sprzedaż z kasy, a WEW ich nie ma (migracja 0494).
_KOLUMNY_RAPORTU_KASY = ("k_10", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20")
_KOLUMNY_ZAKUP_K = ("k_40", "k_41", "k_42", "k_43")
_GTU_POLA = tuple(f"gtu_{i:02d}" for i in range(1, 14))


def _miesiac_przed(okres: str) -> str:
    """Miesiąc 'YYYY-MM' bezpośrednio przed `okres`."""
    rok, miesiac = (int(x) for x in okres.split("-"))
    return f"{rok - 1}-12" if miesiac == 1 else f"{rok}-{miesiac - 1:02d}"


_WZOR_OKRESU = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


def _sprawdz_okres_wpisu(okres: str) -> None:
    """Okres wpisu nadwyżki to RRRR-MM. Zły okres odmawia, zanim cokolwiek się policzy."""
    if _WZOR_OKRESU.fullmatch(okres) is None:
        raise NieprawidloweDaneError(f"Okres {okres!r} musi mieć postać RRRR-MM.", kod="jpk.nadwyzka_zly_okres")


def nadwyzka_otwarcia(conn: sqlite3.Connection, okres: str) -> Decimal | None:
    """Kwota P_39 wpisana przez człowieka za `okres` (`zapisz_nadwyzke_otwarcia`), albo None."""
    wiersz = conn.execute("SELECT kwota FROM jpk_nadwyzka_otwarcia WHERE okres = ?", (okres,)).fetchone()
    return _dec(wiersz[0]) if wiersz is not None else None


def zapisz_nadwyzke_otwarcia(conn: sqlite3.Connection, okres: str, kwota: Decimal) -> None:
    """Zapisuje P_39 za `okres` (miesiąc pliku JPK) z deklaracji złożonej poza programem; zero też jest kwotą.
    Nadpisuje wcześniejszy wpis. Kwota ujemna i zły okres to odmowa przed zapisem."""
    _sprawdz_okres_wpisu(okres)
    if kwota < _ZERO:
        raise NieprawidloweDaneError(
            f"Nadwyżka z poprzedniej deklaracji nie może być ujemna, jest {kwota} zł.",
            kod="jpk.nadwyzka_ujemna",
        )
    conn.execute(
        "INSERT INTO jpk_nadwyzka_otwarcia (okres, kwota) VALUES (?, ?) "
        "ON CONFLICT(okres) DO UPDATE SET kwota = excluded.kwota",
        (okres, str(kwota.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))),
    )


def _przed_czynnym_statusem(cfg: Konfiguracja | None, conn: sqlite3.Connection, poprzedni: str) -> bool:
    """Czy cały `poprzedni` leży przed rozpoczęciem działalności albo przed statusem czynnym podatnika VAT.

    Wtedy poprzedniej deklaracji być nie mogło, więc P_39 wynosi zero bez wpisu. Warunek to brak dnia czynnego
    od początku działalności (`config.toml` [dzialalnosc] data_rozpoczecia) do końca `poprzedni`: rozstrzyga
    `podatki.profil.czynny_w_okresie`, czyli profil, a dla dni bez profilu status z configu. Odpowiedź `None`
    (mieszany okres, status do uzupełnienia) to niewiadoma, więc `False`. Brak `cfg` albo daty startu też
    to niewiadoma: program nie zgaduje, od kiedy podatnik istnieje."""
    if cfg is None:
        return False
    try:
        od = cfg.data_rozpoczecia
    except KonfiguracjaError:
        return False
    pierwszy, ostatni = podatki_profil.dni_okresu(poprzedni, od)
    wynik = podatki_profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=pierwszy, ostatni_dzien=ostatni, od_dzialalnosci=od
    )
    return wynik is False


def odczyt_lub_powod(czytaj: Callable[[], Decimal]) -> tuple[Decimal | None, str]:
    """Kwota z `czytaj` jako `(kwota, "")`, a gdy brak P_39, `(None, powód)`. Inne odmowy lecą dalej: nie są
    łapane po cichu, bo tylko brak nadwyżki ma być pokazany jako pozycja z powodem."""
    try:
        return czytaj(), ""
    except NieprawidloweDaneError as blad:
        if blad.kod != KOD_BRAK_NADWYZKI_OTWARCIA:
            raise
        return None, str(blad)


def _p39_okresu(
    conn: sqlite3.Connection, cfg: Konfiguracja | None, okres: str, poprzedni: str
) -> tuple[Decimal | None, str]:
    """P_39 pliku za `okres`, czyli P_62 za `poprzedni`: okres bezpośrednio przed `okres` (miesiąc przed nim w
    JPK_V7M, ostatni miesiąc poprzedniego kwartału w JPK_V7K).

    Źródła w tej kolejności:
    1. Plik, który urząd przyjął za `poprzedni` (`przyjety_plik_poprzedniego`), gdy jest czytelny i nie ma po nim
       złożenia poza programem. Szkic w tabelach deklaracji nie jest tu źródłem, bo ponowne generowanie go nadpisuje.
    2. Wpis człowieka za `okres` (`zapisz_nadwyzke_otwarcia`, także zero).
    3. Deklaracja za `poprzedni` w programie (`jpk_v7k_deklaracja` z z_deklaracja = 1 albo `jpk_v7m_deklaracja`),
       tylko gdy urząd niczego nie przyjął. Deklaracja może też pochodzić z przejścia między metodami kwartalną
       i miesięczną (art. 99 ust. 3c–3e, 5 i 6 ustawy o VAT).
    4. Zero, gdy cały `poprzedni` leży przed startem działalności albo przed statusem czynnym
       (`_przed_czynnym_statusem`).
    Gdy przyjęcie nie ma czytelnego pliku i nie ma wpisu, wynik to `(None, powód)` z nazwą pliku, bez sięgania po
    szkic. Bez żadnego źródła też `(None, powód)`: odmowę niesie dopiero odczyt kwoty (`DaneOkresuJPK.p_39`), a
    zbieranie danych nie rzuca, bo P_38 i ewidencja tej nadwyżki nie potrzebują."""
    przyjety = przyjety_plik_poprzedniego(conn, cfg, poprzedni)
    wpisana = nadwyzka_otwarcia(conn, okres)
    if przyjety is not None:
        if przyjety.liczy_sie and przyjety.pola is not None:
            return przyjety.pola.get("P_62", _ZERO), ""
        if wpisana is not None:
            return wpisana, ""
        if przyjety.pola is not None:
            powod = (
                f"Za {poprzedni} urząd przyjął plik {przyjety.nazwa}, ale po nim złożono korektę poza programem, "
                "więc jego kwota nie jest pewna."
            )
        else:
            powod = przyjety.powod
        return None, (
            f"{powod} Wpisz nadwyżkę z deklaracji złożonej poza programem: "
            f"jpk nadwyzka-otwarcia --okres {okres} --kwota KWOTA (0, gdy nie ma nadwyżki)."
        )
    if wpisana is not None:
        return wpisana, ""
    wiersz = conn.execute(
        "SELECT p_62 FROM ("
        "SELECT p_62_do_przeniesienia AS p_62, 0 AS zrodlo FROM jpk_v7k_deklaracja "
        "WHERE okres = ? AND z_deklaracja = 1 "
        "UNION ALL "
        "SELECT p_62_do_przeniesienia, 1 FROM jpk_v7m_deklaracja WHERE okres = ?"
        ") WHERE p_62 IS NOT NULL ORDER BY zrodlo LIMIT 1",
        (poprzedni, poprzedni),
    ).fetchone()
    if wiersz is not None:
        return _dec(wiersz[0]), ""
    if _przed_czynnym_statusem(cfg, conn, poprzedni):
        return _ZERO, ""
    return None, (
        f"W programie nie ma deklaracji za {poprzedni}, więc nadwyżka do przeniesienia (P_39) za {okres} "
        "nie jest znana. Wpisz ją z deklaracji złożonej poza programem: "
        f"jpk nadwyzka-otwarcia --okres {okres} --kwota KWOTA (0, gdy nie ma nadwyżki)."
    )


def _kod_kraju_tin_sprzedaz(rodzaj_id: str, kod_kraju: str) -> str | None:
    """`KodKrajuNadaniaTIN` nabywcy sprzedaży. Tylko numer VAT UE niesie kod kraju
    nadania (prefiks VAT UE, czyli EL dla Grecji, bo schema wyklucza GR). Nabywca
    krajowy ma NIP bez kodu, a numer spoza UE nie ma kodu kraju w konwencji
    zakupu (`rejestr_vat.import_uslug`), więc element się pomija."""
    if rodzaj_id != "vat_ue":
        return None
    return prefiks_vat_ue(kod_kraju)


def _spis_zaprzestania(conn: sqlite3.Connection, okres: str) -> tuple[Decimal, str]:
    """Podatek od spisu z natury z dnia zakończenia, jeśli wypada w `okres`, i data tego spisu (pusta, gdy brak podatku).

    Stawkę VAT niesie tylko spis z dnia zakończenia (`kpir.model.zapisz_pozycje_remanentu`),
    więc składniki ze stawką (zbiór `spis_vat` albo `oba`) w danym miesiącu to cały spis zaprzestania,
    a wyposażenie spisu VAT, które nie jest w remanencie, też tu wchodzi. Podatek liczy
    `PozycjaRemanentu.podatek_vat` (podstawa: cena nabycia, art. 14 ust. 8 ustawy o VAT).

    Okres to miesiąc dnia zakończenia (JPK_V7M) albo kwartał, do którego on należy (JPK_V7K, sumowany w
    `zbierz_kwartal`). Art. 14 ust. 5 zdanie drugie ustawy o VAT w brzmieniu od 1.01.2027 (DU/2026/1270,
    art. 1 pkt 3) wykazuje tę kwotę w deklaracji za okres obejmujący dzień zaprzestania."""
    wiersze = conn.execute(
        "SELECT p.nazwa, p.ilosc, p.jm, p.cena_jednostkowa, p.stawka_vat, p.zbior, r.data "
        "FROM pozycja_remanentu p JOIN remanent r ON r.id = p.remanent_id "
        "WHERE r.typ = 'koncowy' AND substr(r.data, 1, 7) = ? AND p.stawka_vat IS NOT NULL "
        "ORDER BY p.lp",
        (okres,),
    ).fetchall()
    podatek = sum(
        (
            kpir_model.PozycjaRemanentu(
                nazwa=w[0],
                ilosc=Decimal(w[1]),
                jm=w[2],
                cena_jednostkowa=Decimal(w[3]),
                zbior=w[5],
                stawka_vat=w[4],
            ).podatek_vat
            for w in wiersze
        ),
        _ZERO,
    )
    return podatek, min((w[6] for w in wiersze), default="")


def znacznik_sprzedazy(
    *, nr_ksef: str | None, off: int, offline_przypadek: str | None
) -> ZnacznikDowodu | None:
    """Znacznik wiersza sprzedaży albo `None`, gdy faktura ma numer KSeF (wtedy zapisuje się
    `NrKSeF`). `nr_ksef` to numer z faktury sprzedaży, nie z kopii w rejestrze: dosyłka i
    rozstrzygnięcie zapisują numer tylko tam. `OFF` tylko dla awarii z art. 106nf ust. 1.
    Komunikat z art. 106ng (awaria całkowita) to faktura wystawiona poza KSeF, więc `BFK`.
    Pozostałe faktury offline (offline24 bez przypadku, niedostępność z art. 106nh) to dowód
    inny niż faktura (`DI`). Faktura spoza KSeF bez trybu offline to `BFK`."""
    if nr_ksef:
        return None
    if off:
        if offline_przypadek == "awaria":
            return "OFF"
        if offline_przypadek == "komunikat":
            return "BFK"
        return "DI"
    return "BFK"


def znacznik_nabycia(rodzaj: str) -> ZnacznikDowodu:
    """WNT to faktura dostawcy z UE (`BFK`). Import towarów (art. 33a) rozlicza się na zgłoszeniu
    celnym, czyli dowodzie innym niż faktura (`DI`)."""
    return "DI" if rodzaj == "IMP" else "BFK"


def znacznik_zakupu(*, nr_ksef: str | None, bfk: bool, dokument_zakupu: str | None) -> ZnacznikDowodu | None:
    """Znacznik zakupu bez numeru KSeF. VAT RR wystawiony poza KSeF to dowód inny niż faktura
    (`DI`): tabela MF dla zakupów wymienia dokumenty VAT-RR wystawione poza KSeF jako DI.
    Pozostały zakup spoza KSeF z flagą `bfk` to `BFK`. Zakup bez numeru i bez tej flagi to
    `None`, a wiersz odmawia, bo program nie zgaduje."""
    if dokument_zakupu == "VAT_RR" and not nr_ksef:
        return "DI"
    return "BFK" if bfk else None


def _vat_zakupu_ujety(conn: sqlite3.Connection, w: sqlite3.Row) -> Decimal:
    """VAT wiersza zakupu wchodzący do P_48: K_41 dla środków trwałych, K_43 dla pozostałych."""
    return _kwoty_zakupu(conn, w).get("k_41" if w["srodek_trwaly"] else "k_43", _ZERO)


def _korekty_zakupu_dopisanych(
    conn: sqlite3.Connection, okres: str, wiersze: list[sqlite3.Row]
) -> list[WierszZakupu]:
    """Zbiorcza korekta podatku naliczonego (art. 91 ust. 7d) za zakupy dopisane do P_48 okresu `okres`.

    Objaśnienie 10 do rozporządzenia z 15.10.2019 (Dz.U. 2019 poz. 1988): korekty z art. 90a-90c i 91 ujmuje się
    zbiorczo, osobno dla środków trwałych (K_44) i dla pozostałych towarów i usług (K_45). Wiersz to dowód WEW bez
    kontrahenta; data to ostatni dzień okresu, w którym korekta wchodzi do deklaracji. Grupa bez VAT nie daje wiersza."""
    grupy: dict[str, list[Decimal]] = {"k_44": [], "k_45": []}
    for w in wiersze:
        grupy["k_44" if w["srodek_trwaly"] else "k_45"].append(_vat_zakupu_ujety(conn, w))
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    koniec = date(rok, miesiac, calendar.monthrange(rok, miesiac)[1]).isoformat()
    return [
        WierszZakupu(
            lp=0,
            nr_dostawcy="BRAK",
            nazwa_dostawcy="BRAK",
            dowod_zakupu=f"KOREKTA-ART91-7D-{okres}",
            data_zakupu=koniec,
            data_wplywu=None,
            nr_ksef=None,
            dokument_zakupu="WEW",
            imp=False,
            srodek_trwaly=kolumna == "k_44",
            kwoty={kolumna: sum(vat_grupy, _ZERO)},
            znacznik="DI",
        )
        for kolumna, vat_grupy in grupy.items()
        if vat_grupy
    ]


def _import_bez_wiersza_przy_czynnym(conn: sqlite3.Connection, cfg: Konfiguracja | None, okres: str) -> None:
    """Import usług bez wiersza rejestru VAT, a na dzień obowiązku podatnik czynny. Taki import zapisano, gdy podatnik
    był nieczynny (prawo `brak`, bez wiersza), a potem status się zmienił, np. rejestracja z datą wsteczną. Bez wiersza
    import nie wchodzi do JPK_V7M po cichu, więc JPK odmawia i wskazuje wybór prawa, który wiersz zakłada. Bez `cfg`
    nie ma zapasowego statusu z configu, więc liczy się kartoteka."""
    kandydaci = conn.execute(
        "SELECT f.id, f.numer_faktury, f.data_obowiazku FROM faktura_zakupu f "
        "WHERE f.zrodlo = 'poza_ksef' AND COALESCE(f.art17_dostawa, 0) = 0 AND f.usluga_zwolniona IS NOT 1 "
        "AND f.podatek_import_pln IS NOT NULL AND substr(f.data_obowiazku, 1, 7) = ? "
        "AND (f.prawo_do_odliczenia_importu IS NULL OR f.prawo_do_odliczenia_importu = 'brak') "
        "AND f.anulowany_powod IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM rejestr_vat_import_uslug i WHERE i.faktura_zakupu_id = f.id) "
        "ORDER BY f.id",
        (okres,),
    ).fetchall()
    for fid, numer, data_obow in kandydaci:
        dzien = date.fromisoformat(data_obow)
        status: str | None
        if cfg is not None:
            status = podatki_profil.status_vat_biezacy(cfg, conn, dzien)
        else:
            okres_statusu = kartoteka_vat.na_dzien(conn, dzien)
            status = None if okres_statusu is None else okres_statusu.status_vat
        if status == "czynny":
            raise NieprawidloweDaneError(
                f"Import usług {numer} (faktura zakupu id={fid}) ma dzień obowiązku {data_obow}, a podatnik był wtedy "
                f"czynny, więc wiersz rejestru VAT nie powstał przy zapisie i JPK za {okres} nie powstaje. Uzupełnij prawo: "
                f"rejestr-vat import-uslug-odliczenie --faktura {fid} --odliczenie pelne|pojazd-50|proporcja-art90|brak.",
                kod="rejestr_vat.import_uslug_bez_wiersza",
            )


def _dodaj_import_uslug(conn: sqlite3.Connection, okres: str, sprzedaz: list[WierszSprzedazy]) -> None:
    """Import usług (migracja 0050): strona sprzedażowa K_27/K_28 albo K_29/K_30. Wiersze dopisuje po krajowych,
    numeracja ciągła. Wycofany import (`anulowany_powod`) nie wchodzi."""
    # Import usług (migracja 0050): strona sprzedażowa to SprzedazWiersz z
    # K_27/K_28 albo K_29/K_30. Wiersze idą po krajowych, numeracja ciągła.
    wiersze_import = conn.execute(
        "SELECT * FROM rejestr_vat_import_uslug WHERE okres = ? AND anulowany_powod IS NULL ORDER BY faktura_zakupu_id",
        (okres,),
    ).fetchall()
    for w in wiersze_import:
        kwoty = {k: _dec(w[k]) for k in _KOLUMNY_IMPORT_USLUG_K if w[k] is not None}
        sprzedaz.append(
            WierszSprzedazy(
                lp=len(sprzedaz) + 1,
                nr_kontrahenta=w["nr_kontrahenta"],
                nazwa_kontrahenta=w["nazwa_kontrahenta"],
                dowod_sprzedazy=w["dowod_sprzedazy"],
                data_wystawienia=w["data_wystawienia"],
                data_sprzedazy=w["data_sprzedazy"],
                nr_ksef=None,
                typ_dokumentu=None,
                gtu=(),
                tp=False,
                kwoty=kwoty,
                kod_kraju_tin=w["kod_kraju_tin"],
                znacznik="BFK",
            )
        )


def _dodaj_dostawy_art17(conn: sqlite3.Connection, okres: str, sprzedaz: list[WierszSprzedazy]) -> None:
    """Dostawa z art. 17 ust. 1 pkt 5 ustawy o VAT: strona sprzedażowa K_31/K_32. Zakupowa jest w `rejestr_vat_zakup`."""
    # Dostawa towarów, dla której podatnikiem jest nabywca (art. 17 ust. 1 pkt 5 ustawy o VAT):
    # strona sprzedażowa to K_31/K_32 (P_31/P_32). Zakupowa jest w `rejestr_vat_zakup` jak każdy zakup.
    wiersze_art17 = conn.execute(
        "SELECT * FROM rejestr_vat_dostawa_art17 WHERE okres = ? AND anulowany_powod IS NULL ORDER BY faktura_zakupu_id",
        (okres,),
    ).fetchall()
    for w in wiersze_art17:
        kwoty = {k: _dec(w[k]) for k in _KOLUMNY_ART17_K if w[k] is not None}
        sprzedaz.append(
            WierszSprzedazy(
                lp=len(sprzedaz) + 1,
                nr_kontrahenta=w["nr_kontrahenta"],
                nazwa_kontrahenta=w["nazwa_kontrahenta"],
                dowod_sprzedazy=w["dowod_sprzedazy"],
                data_wystawienia=w["data_wystawienia"],
                data_sprzedazy=w["data_sprzedazy"],
                nr_ksef=None,
                typ_dokumentu=None,
                gtu=(),
                tp=False,
                kwoty=kwoty,
                kod_kraju_tin=w["kod_kraju_tin"],
                znacznik="BFK",
            )
        )


def _dodaj_nabycia_sprzedaz(
    sprzedaz: list[WierszSprzedazy], wiersze_nabyc: tuple[rv_nabycie.WierszNabycia, ...]
) -> None:
    """WNT i import towarów (art. 33a): strona sprzedażowa, K_23/K_24 WNT albo K_25/K_26 import."""
    # WNT i import towarów (art. 33a): jeden wiersz nabycia to strona sprzedażowa
    # (K_23/K_24 WNT, K_25/K_26 import) i strona zakupowa (K_42/K_43 według prawa do odliczenia).
    # Numeracja wierszy jak przy importie usług: ciągła w każdej ewidencji.
    for n in rv_nabycie.zgrupuj_dokumenty(wiersze_nabyc):
        if n.rodzaj == "WNT":
            kwoty_sprzedaz = {"k_23": n.netto_pln, "k_24": n.podatek_pln}
        else:
            kwoty_sprzedaz = {"k_25": n.netto_pln, "k_26": n.podatek_pln}
        sprzedaz.append(
            WierszSprzedazy(
                lp=len(sprzedaz) + 1,
                nr_kontrahenta=n.nr_kontrahenta,
                nazwa_kontrahenta=n.nazwa_kontrahenta,
                dowod_sprzedazy=n.dowod,
                data_wystawienia=n.data_wystawienia,
                data_sprzedazy=None,
                nr_ksef=None,
                typ_dokumentu=None,
                gtu=(),
                tp=False,
                kwoty=kwoty_sprzedaz,
                kod_kraju_tin=n.kod_kraju_tin,
                znacznik=znacznik_nabycia(n.rodzaj),
            )
        )


def _wiersze_nabyc_zakupu(
    wiersze_zakupu: tuple[rv_nabycie.WierszNabycia, ...], okres: str, *, odmawiaj: bool
) -> list[WierszZakupu]:
    """Zakup z nabyć (WNT i import towarów): K_40/K_41 albo K_42/K_43 według środka trwałego. Przy braku kwot JPK odmawia
    (`odmawiaj=True`), a CSV zakupu pomija taki wiersz (`odmawiaj=False`), bo eksport nie przerywa się na jednym nabyciu."""
    wiersze: list[WierszZakupu] = []
    for n in rv_nabycie.zgrupuj_dokumenty(wiersze_zakupu, wedlug_srodka_trwalego=True):
        srodek = n.srodek_trwaly
        vat = n.vat_do_odliczenia_pln
        # Wiersze wyżej mają VAT i znacznik (filtr i odmowa wyżej), a grupa tylko je sumuje. Brak wartości to
        # odmowa, nie zero, bo JPK z dziurą w kwotach byłby cichym błędem.
        if srodek is None or vat is None:
            if not odmawiaj:
                continue
            raise NieprawidloweDaneError(
                f"Nabycie {n.dowod} ({n.rodzaj}) z okresu {okres} nie ma kompletu kwot i znacznika środka trwałego, "
                f"więc JPK za {okres} nie powstaje. Popraw wiersz w rejestrze VAT.",
                kod="rejestr_vat.nabycie_bez_kwot",
            )
        wiersze.append(
            WierszZakupu(
                lp=len(wiersze) + 1,
                nr_dostawcy=n.nr_kontrahenta,
                nazwa_dostawcy=n.nazwa_kontrahenta,
                dowod_zakupu=n.dowod,
                data_zakupu=n.data_wystawienia,
                data_wplywu=None,
                nr_ksef=None,
                dokument_zakupu=None,
                imp=n.rodzaj == "IMP",
                srodek_trwaly=srodek,
                kwoty=(
                    {"k_40": n.netto_pln, "k_41": vat}
                    if srodek
                    else {"k_42": n.netto_pln, "k_43": vat}
                ),
                kod_kraju_tin=n.kod_kraju_tin,
                znacznik=znacznik_nabycia(n.rodzaj),
            )
        )
    return wiersze


def _dodaj_nabycia_zakup(
    zakup: list[WierszZakupu], wiersze_zakupu: tuple[rv_nabycie.WierszNabycia, ...], okres: str
) -> None:
    """Dopisuje do ewidencji zakupu nabycia z `_wiersze_nabyc_zakupu` (JPK: z odmową przy braku kwot)."""
    for w in _wiersze_nabyc_zakupu(wiersze_zakupu, okres, odmawiaj=True):
        zakup.append(replace(w, lp=len(zakup) + 1))


def wiersze_sprzedazy_zrodel(conn: sqlite3.Connection, okres: str) -> list[WierszSprzedazy]:
    """Wiersze sprzedaży z tych samych źródeł co JPK, których CSV rejestru nie wykazuje inaczej: import usług,
    dostawy art. 17 i nabycia WNT/import towarów. Eksport CSV bierze je stąd, żeby nie powielać zapytań."""
    sprzedaz: list[WierszSprzedazy] = []
    _dodaj_import_uslug(conn, okres, sprzedaz)
    _dodaj_dostawy_art17(conn, okres, sprzedaz)
    _dodaj_nabycia_sprzedaz(sprzedaz, rv_nabycie.wiersze_okresu(conn, okres))
    return sprzedaz


def wiersze_zakupu_nabyc(conn: sqlite3.Connection, okres: str) -> list[WierszZakupu]:
    """Nabycia WNT i import towarów z prawem do odliczenia po stronie zakupu, tak jak JPK (K_40–K_43), bez odmowy
    przy braku kwot: CSV zakupu pomija takie nabycie, a JPK za ten okres odmawia."""
    wiersze_nabyc = rv_nabycie.wiersze_okresu(conn, okres)
    wiersze_zakupu = tuple(w for w in wiersze_nabyc if w.vat_do_odliczenia_pln is not None)
    return _wiersze_nabyc_zakupu(wiersze_zakupu, okres, odmawiaj=False)


def zbierz(
    conn: sqlite3.Connection,
    okres: str,
    *,
    korekty: KorektyZakupu = BRAK_KOREKT,
    zwrot_termin: str | None = None,
    cfg: Konfiguracja | None = None,
    z_nadwyzka: bool = True,
    mpp: ParaMpp | None = None,
) -> DaneOkresuJPK:
    """Zbiera wszystkie wiersze `rejestr_vat_sprzedaz`/`rejestr_vat_zakup`
    danego okresu ('YYYY-MM') i P_39 (nadwyżka z poprzedniej deklaracji —
    P_62 deklaracji za miesiąc przed okresem, zob. `_p39_okresu`; bez takiej
    deklaracji w programie P_39 to wpis `zapisz_nadwyzke_otwarcia`). Bez wpisu P_39 jest nieznane i `zbierz` tego
    NIE rzuca: ewidencja, P_37 i P_38 powstają, a odmowa przychodzi przy odczycie kwoty zależnej od P_39.
    `z_nadwyzka=False` pomija P_39 (zbiera tylko ewidencję; `zbierz_kwartal` tak zbiera miesiące kwartału).
    Dla okresu kwartalnego P_39 należy do deklaracji kwartalnej, którą liczy `zbierz_kwartal`, więc `zbierz` go nie szuka.

    `korekty` wyłącza z P_48 i ewidencji zakupy okresu i dopisuje zakupy z innych
    okresów (wylicza `uslugi.zwolnienie_vat.korekty_zakupu`). Wywołania spoza warstwy
    usług bez utraty zwolnienia zostawiają `BRAK_KOREKT`."""
    # Połączenie jest wołającego (często czyta krotkami), więc `row_factory` wraca do jego wartości.
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        return _zbierz(
            conn, okres, korekty=korekty, zwrot_termin=zwrot_termin, cfg=cfg, z_nadwyzka=z_nadwyzka, mpp=mpp
        )
    finally:
        conn.row_factory = poprzednie


def _zbierz(
    conn: sqlite3.Connection,
    okres: str,
    *,
    korekty: KorektyZakupu,
    zwrot_termin: str | None,
    cfg: Konfiguracja | None,
    z_nadwyzka: bool,
    mpp: ParaMpp | None,
) -> DaneOkresuJPK:
    zaplacone_mpp, zakupy_bez_znacznika_mpp = mpp if mpp is not None else _mpp_faktur(conn)
    # Przemieszczenie bez rozliczonego call-off po terminie nie ma WDT w okresie, więc JPK
    # za ten okres nie powstaje, dopóki wysyłka nie zostanie rozliczona.
    rv_przemieszczenia.sprawdz_zaleglosci(conn, okres)

    # Kod kraju nabywcy i rodzaj identyfikatora są na fakturze, nie w rejestrze.
    # WDT i eksport (K_21, K_22) wchodzą tu przez `rejestr_vat.nabycie.wywoz_do_okresu`: każde ogniwo łańcucha
    # (korzeń i korekty) to osobny wiersz z własnym numerem i datą, a okres i stawkę 0 % ustala łańcuch. Tutaj zostają
    # tylko wiersze bez K_21 i K_22, tak jak w ewidencji bez wywozu.
    wiersze_sprzedaz = [
        (w, {k: _dec(w[k]) for k in _KOLUMNY_SPRZEDAZ_K if w[k] is not None})
        for w in conn.execute(
            "SELECT w.*, f.nabywca_kod_kraju, f.nabywca_rodzaj_id, f.nr_ksef AS nr_ksef_faktury, "
            "f.offline_przypadek FROM rejestr_vat_sprzedaz w "
            "LEFT JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id "
            "WHERE w.okres = ? AND w.kasowa = 0 AND w.oss_procedura = 0 AND w.k_21 IS NULL AND w.k_22 IS NULL "
            "AND (f.status IS NULL OR f.status <> 'odrzucona') "
            "ORDER BY w.faktura_sprzedazy_id",
            (okres,),
        ).fetchall()
    ]
    wywoz, odmowy_pozycji = rv_nabycie.wywoz_do_okresu(conn, okres)
    kwartalny = rv_nabycie.okres_kwartalny(conn, okres)
    wiersze_sprzedaz.extend(wywoz)
    # Metoda kasowa: faktura wchodzi do JPK częściami, w okresie zapłaty albo 180. dnia (art. 21 ust. 1).
    wiersze_sprzedaz.extend(vat_kasowy.wiersze_okresu(conn, okres))
    sprzedaz = []
    for lp, (w, kwoty) in enumerate(wiersze_sprzedaz, start=1):
        gtu = tuple(kod[-2:] for kod in _GTU_POLA if w[kod] == 1)
        nr_ksef = w["nr_ksef_faktury"]
        sprzedaz.append(
            WierszSprzedazy(
                lp=lp,
                nr_kontrahenta=w["nr_kontrahenta"],
                nazwa_kontrahenta=w["nazwa_kontrahenta"],
                dowod_sprzedazy=w["dowod_sprzedazy"],
                data_wystawienia=w["data_wystawienia"],
                data_sprzedazy=w["data_sprzedazy"],
                nr_ksef=nr_ksef,
                typ_dokumentu=w["typ_dokumentu"],
                gtu=gtu,
                tp=bool(w["tp"]),
                wsto_ee=bool(w["wsto_ee"]),
                kwoty=kwoty,
                kod_kraju_tin=_kod_kraju_tin_sprzedaz(
                    w["nabywca_rodzaj_id"], w["nabywca_kod_kraju"]
                ),
                znacznik=znacznik_sprzedazy(
                    nr_ksef=nr_ksef, off=w["off"], offline_przypadek=w["offline_przypadek"]
                ),
                faktura_sprzedazy_id=w["faktura_sprzedazy_id"],
            )
        )

    _dodaj_import_uslug(conn, okres, sprzedaz)
    _dodaj_dostawy_art17(conn, okres, sprzedaz)

    # Dokumenty wewnętrzne (art. 7 ust. 2, art. 8 ust. 2 ustawy o VAT): dowód bez
    # faktury, więc BFK i TypDokumentu WEW. Dokument bez kwot (VAT nie powstał) nie
    # wchodzi do ewidencji.
    wiersze_wewnetrzne = conn.execute(
        "SELECT * FROM rejestr_vat_wewnetrzny WHERE okres = ? AND powod_braku_vat IS NULL "
        "AND anulowany_powod IS NULL "
        "ORDER BY id",
        (okres,),
    ).fetchall()
    for w in wiersze_wewnetrzne:
        kwoty = {k: _dec(w[k]) for k in _KOLUMNY_WEWNETRZNE_K if w[k] is not None}
        sprzedaz.append(
            WierszSprzedazy(
                lp=len(sprzedaz) + 1,
                nr_kontrahenta="BRAK",
                nazwa_kontrahenta=w["nazwa_odbiorcy"],
                dowod_sprzedazy=w["dowod_sprzedazy"],
                data_wystawienia=w["data_zdarzenia"],
                data_sprzedazy=None,
                nr_ksef=None,
                typ_dokumentu="WEW",
                gtu=(),
                tp=False,
                kwoty=kwoty,
                znacznik="DI",
            )
        )

    # Spis z natury na dzień zakończenia działalności (art. 14 ust. 5 ustawy o VAT) niesie K_33 w ewidencji:
    # dokument wewnętrzny bez kontrahenta, tak jak pozostałe dowody WEW. Bez tego wiersza P_33 i P_38 nie zgadzają się
    # z ewidencją (SprzedazCtrl/PodatekNalezny), a podgląd programu porównuje je ze sobą.
    podatek_spisu, data_spisu = _spis_zaprzestania(conn, okres)
    if podatek_spisu != _ZERO:
        sprzedaz.append(
            WierszSprzedazy(
                lp=len(sprzedaz) + 1,
                nr_kontrahenta="BRAK",
                nazwa_kontrahenta="Spis z natury na dzień zakończenia działalności",
                dowod_sprzedazy=f"SPIS-{data_spisu}",
                data_wystawienia=data_spisu,
                data_sprzedazy=None,
                nr_ksef=None,
                typ_dokumentu="WEW",
                gtu=(),
                tp=False,
                kwoty={"k_33": podatek_spisu},
                znacznik="DI",
            )
        )

    # Przemieszczenia bez faktury (art. 11 ust. 1 i 13 ust. 3 ustawy o VAT): WDT i WNT z dokumentem
    # WEW. Wylaczenie z art. 13 ust. 4 nie ma kwot, więc nie wchodzi do wierszy (ma tylko ewidencję).
    zakup_przemieszczen: list[WierszZakupu] = []
    # WDT z przemieszczenia wykazuje się jak WDT z faktury (art. 42 ust. 12 i 14 ustawy o VAT): ze stawką 0 % w okresie
    # obowiązku, albo ze stawką krajową w późniejszym okresie, albo wcale, gdy dowodu i stawki brak.
    wdt_przemieszczen, odmowy_przemieszczen = rv_nabycie.wywoz_przemieszczen_do_okresu(conn, okres)
    odmowy_pozycji = (*odmowy_pozycji, *odmowy_przemieszczen)
    # Nieznana metoda JPK przy WDT z przemieszczenia odmawia pozycji, a nie całego okresu: taka odmowa idzie na listę
    # odmów, jak w `wywoz_przemieszczen_do_okresu`, a pozostałe uwagi okresu zostają.
    try:
        uwagi_pozycji = rv_nabycie.uwagi_przemieszczen_do_okresu(conn, okres)
    except NieprawidloweDaneError as blad:
        if blad.kod != "rejestr_vat.metoda_jpk_nieznana":
            raise
        odmowy_pozycji = (*odmowy_pozycji, str(blad))
        uwagi_pozycji = ()
    wnt_przemieszczen = [
        (p, {"k_23": _dec(p["k_23"]), "k_24": _dec(p["k_24"])})
        for p in conn.execute(
            "SELECT * FROM rejestr_vat_przemieszczenie WHERE okres = ? AND rodzaj = 'wnt' AND anulowany_powod IS NULL ORDER BY id",
            (okres,),
        ).fetchall()
    ]
    # Kolejność wierszy po id przemieszczenia, jak wcześniej (WDT i WNT w jednym ciągu).
    for p, kwoty_sprzedazy in sorted([*wnt_przemieszczen, *wdt_przemieszczen], key=lambda para: para[0]["id"]):
        nazwa = (
            f"Przemieszczenie własnego towaru do {p['kraj']}"
            if p["rodzaj"] == "wdt"
            else f"Przemieszczenie własnego towaru z {p['kraj']}"
        )
        sprzedaz.append(
            WierszSprzedazy(
                lp=len(sprzedaz) + 1,
                nr_kontrahenta="BRAK",
                nazwa_kontrahenta=nazwa,
                dowod_sprzedazy=p["dowod_sprzedazy"],
                data_wystawienia=p["data_przemieszczenia"],
                data_sprzedazy=None,
                nr_ksef=None,
                typ_dokumentu="WEW",
                gtu=(),
                tp=False,
                kwoty=kwoty_sprzedazy,
                kod_kraju_tin=prefiks_vat_ue(p["kraj"]) if p["rodzaj"] == "wnt" else None,
                znacznik="DI",
            )
        )
        if p["rodzaj"] == "wnt" and p["prawo_do_odliczenia"] in ("pelne", "czesciowe"):
            zakup_przemieszczen.append(
                WierszZakupu(
                    lp=0,
                    nr_dostawcy="BRAK",
                    nazwa_dostawcy=nazwa,
                    dowod_zakupu=p["dowod_sprzedazy"],
                    data_zakupu=p["data_przemieszczenia"],
                    data_wplywu=None,
                    nr_ksef=None,
                    dokument_zakupu="WEW",
                    imp=False,
                    srodek_trwaly=False,
                    kwoty={"k_42": _dec(p["k_42"]), "k_43": _dec(p["k_43"])},
                    kod_kraju_tin=prefiks_vat_ue(p["kraj"]),
                    znacznik="DI",
                )
            )

    wiersze_nabyc = rv_nabycie.wiersze_okresu(conn, okres)
    _dodaj_nabycia_sprzedaz(sprzedaz, wiersze_nabyc)

    # Raporty dobowe z kasy (RO, rejestr_vat/raport_kasy.py): sprzedaż zaewidencjonowana kasa
    # bez faktury, więc BFK i TypDokumentu RO. Kontrahent nieznany, więc BRAK.
    wiersze_raportow = conn.execute(
        "SELECT * FROM rejestr_vat_raport_kasy WHERE okres = ? ORDER BY id",
        (okres,),
    ).fetchall()
    for w in wiersze_raportow:
        kwoty = {k: _dec(w[k]) for k in _KOLUMNY_RAPORTU_KASY if w[k] is not None}
        sprzedaz.append(
            WierszSprzedazy(
                lp=len(sprzedaz) + 1,
                nr_kontrahenta="BRAK",
                nazwa_kontrahenta="BRAK",
                dowod_sprzedazy=w["dowod_sprzedazy"],
                data_wystawienia=w["data_raportu"],
                data_sprzedazy=None,
                nr_ksef=None,
                typ_dokumentu="RO",
                gtu=(),
                tp=False,
                kwoty=kwoty,
                znacznik="DI",
            )
        )

    # Faktury zakupu BEZ prawa do odliczenia nie wchodzą do ewidencji JPK
    # (rejestr_vat/README.md — brak podstawy do wykazania K_40-K_43).
    # Zakup dopisany do P_48 po decyzji z art. 91 ust. 7d wchodzi także z prawem `brak`: przy `brak`
    # rejestr nie ma kwot, więc `_kwoty_zakupu` bierze je z faktury (RR: stan po korektach).
    wiersze_zakup = conn.execute(
        "SELECT r.*, f.netto AS f_netto, f.vat AS f_vat, f.waluta AS f_waluta FROM rejestr_vat_zakup r "
        "JOIN faktura_zakupu f ON f.id = r.faktura_zakupu_id "
        "WHERE r.anulowany_powod IS NULL AND r.okres = ? AND r.prawo_do_odliczenia != 'brak' AND r.kasowa = 0 "
        "ORDER BY r.faktura_zakupu_id",
        (okres,),
    ).fetchall()
    # Zakup dopisany do P_48 (art. 91 ust. 7d) był wpisany w swoim okresie, więc tutaj nie jest nowym zakupem:
    # jego VAT idzie zbiorczo jako korekta K_44/K_45 (`_korekty_zakupu_dopisanych`), a nie jako wiersz faktury.
    wiersze_dopisane = conn.execute(
        "SELECT r.*, f.netto AS f_netto, f.vat AS f_vat, f.waluta AS f_waluta FROM rejestr_vat_zakup r "
        "JOIN faktura_zakupu f ON f.id = r.faktura_zakupu_id "
        "WHERE r.anulowany_powod IS NULL AND r.faktura_zakupu_id IN (SELECT value FROM json_each(?)) AND r.kasowa = 0 "
        "ORDER BY r.faktura_zakupu_id",
        (json.dumps(sorted(korekty.dopisane)),),
    ).fetchall()
    zakup: list[WierszZakupu] = []
    # Wiersze zakupu z WNT przemieszczenia otwierają ewidencję zakupu; lp nadaje się po kolei.
    for wiersz in zakup_przemieszczen:
        zakup.append(replace(wiersz, lp=len(zakup) + 1))
    wiersze_zakup = [w for w in wiersze_zakup if w["faktura_zakupu_id"] not in korekty.wykluczone]
    _import_bez_wiersza_przy_czynnym(conn, cfg, okres)
    # Import usług zapisany przed wyborem prawa do odliczenia (migracja 0216) ma wiersz zakupu z dawnym
    # pełnym odliczeniem. Program tego prawa nie zgaduje, więc JPK za okres, w którym ten wiersz wchodzi, odmawia.
    bez_prawa_importu = {
        w["faktura_zakupu_id"]: w
        for w in conn.execute(
            "SELECT i.faktura_zakupu_id, i.okres, f.numer_faktury FROM rejestr_vat_import_uslug i "
            "JOIN faktura_zakupu f ON f.id = i.faktura_zakupu_id "
            "WHERE f.prawo_do_odliczenia_importu IS NULL AND i.anulowany_powod IS NULL"
        ).fetchall()
    }
    for w in (*wiersze_zakup, *wiersze_dopisane):
        if w["faktura_zakupu_id"] in bez_prawa_importu:
            fid = w["faktura_zakupu_id"]
            raise NieprawidloweDaneError(
                f"Import usług {bez_prawa_importu[fid]['numer_faktury']} (faktura zakupu id={fid}) nie ma prawa "
                f"do odliczenia, więc JPK za {okres} nie powstaje. Uzupełnij: rejestr-vat import-uslug-odliczenie "
                f"--faktura {fid} --odliczenie pelne|pojazd-50|proporcja-art90|brak.",
                kod="rejestr_vat.import_uslug_bez_odliczenia",
            )
    # Numer LpZakupu ciągły z wierszami WNT przemieszczenia wyżej, a nie od nowa (JPK_V7M: unikalny LpZakupu).
    uwagi_mk: list[str] = []
    for w in wiersze_zakup:
        _sprawdz_mk_zakupu(conn, w, okres, uwagi_mk)
        kwoty = _kwoty_zakupu(conn, w)
        zakup.append(
            WierszZakupu(
                lp=len(zakup) + 1,
                nr_dostawcy=w["nr_dostawcy"],
                nazwa_dostawcy=w["nazwa_dostawcy"],
                dowod_zakupu=w["dowod_zakupu"],
                data_zakupu=w["data_zakupu"],
                data_wplywu=w["data_wplywu"],
                nr_ksef=w["nr_ksef"],
                dokument_zakupu=w["dokument_zakupu"],
                imp=bool(w["imp"]),
                srodek_trwaly=bool(w["srodek_trwaly"]),
                kwoty=kwoty,
                kod_kraju_tin=w["kod_kraju_tin"],
                znacznik=znacznik_zakupu(
                    nr_ksef=w["nr_ksef"], bfk=bool(w["bfk"]), dokument_zakupu=w["dokument_zakupu"]
                ),
                faktura_zakupu_id=w["faktura_zakupu_id"],
            )
        )

    for korekta_dopisana in _korekty_zakupu_dopisanych(conn, okres, wiersze_dopisane):
        zakup.append(replace(korekta_dopisana, lp=len(zakup) + 1))

    # Zakup na metodzie kasowej (art. 86 ust. 10e ustawy o VAT) wchodzi do ewidencji częściami z zapłat
    # w tym okresie. DokumentZakupu MK niesie wiersz od dostawcy na metodzie kasowej (TDowoduZakupu w XSD), a zakup
    # nabywcy z fakturą od zwykłego dostawcy idzie bez MK.
    for w, kwoty_czesci in vat_kasowy.zakupy_okresu(conn, okres):
        _sprawdz_mk_zakupu(conn, w, okres, uwagi_mk)
        zakup.append(
            WierszZakupu(
                lp=len(zakup) + 1,
                nr_dostawcy=w["nr_dostawcy"],
                nazwa_dostawcy=w["nazwa_dostawcy"],
                dowod_zakupu=w["dowod_zakupu"],
                data_zakupu=w["data_zakupu"],
                data_wplywu=w["data_wplywu"],
                nr_ksef=w["nr_ksef"],
                dokument_zakupu=w["dokument_zakupu"],
                imp=False,
                srodek_trwaly=bool(w["srodek_trwaly"]),
                kwoty=kwoty_czesci,
                kod_kraju_tin=w["kod_kraju_tin"],
                znacznik=znacznik_zakupu(
                    nr_ksef=w["nr_ksef"], bfk=bool(w["bfk"]), dokument_zakupu=w["dokument_zakupu"]
                ),
                faktura_zakupu_id=w["faktura_zakupu_id"],
            )
        )

    # Wiersze korekt okresu idą za rejestrem, z kolejnym numerem Lp (korekta jest osobnym
    # wierszem ewidencji, nie zmianą wiersza faktury, do której się odnosi).
    for korekta in korekty.sprzedaz:
        sprzedaz.append(replace(korekta, lp=len(sprzedaz) + 1))
    for korekta_zakupu in korekty.zakup:
        zakup.append(replace(korekta_zakupu, lp=len(zakup) + 1))

    if zwrot_termin is not None and zwrot_termin not in ZWROTY_NADWYZKI:
        raise ValueError(
            f"Nieznany zwrot nadwyżki {zwrot_termin!r}: dopuszczone {', '.join(ZWROTY_NADWYZKI)}."
        )

    # Odmowy idą po wszystkich wierszach okresu, także tych z prawem `brak`: wiersz bez wyboru blokuje JPK.
    for w in wiersze_nabyc:
        # Wiersz sprzed wyboru środka trwałego (migracja 0321): bez niego nie wiadomo, czy to K_40/K_41 czy K_42/K_43.
        if w.srodek_trwaly is None:
            raise NieprawidloweDaneError(
                f"Nabycie {w.dowod} ({w.rodzaj}) z okresu {okres} nie ma informacji, czy to środek trwały, więc JPK za "
                f"{okres} nie powstaje. Uzupełnij: rejestr-vat nabycie-odliczenie --id {w.id} "
                "--odliczenie pelne|pojazd-50|proporcja-art90|brak --srodek-trwaly tak|nie.",
                kod="rejestr_vat.nabycie_bez_srodka",
            )
        # Wiersz sprzed wyboru prawa do odliczenia: bez niego nie wiadomo, czy i ile VAT wchodzi do K_43.
        # Odmowa całego okresu, bo JPK bez tego wiersza byłby cichym błędem.
        if w.prawo_do_odliczenia is None:
            raise NieprawidloweDaneError(
                f"Nabycie {w.dowod} ({w.rodzaj}) z okresu {okres} nie ma prawa do odliczenia, więc JPK za {okres} "
                f"nie powstaje. Uzupełnij: rejestr-vat nabycie-odliczenie --id {w.id} "
                "--odliczenie pelne|pojazd-50|proporcja-art90|brak.",
                kod="rejestr_vat.nabycie_bez_odliczenia",
            )
    # Prawo `brak` (art. 88) wiersz wyjmuje z K_40-K_43 wcale, więc odpada przed grupowaniem (rejestr_vat/README.md);
    # grupa dokumentu bierze VAT z pozostałych swoich wierszy.
    wiersze_zakupu = tuple(w for w in wiersze_nabyc if w.vat_do_odliczenia_pln is not None)
    _dodaj_nabycia_zakup(zakup, wiersze_zakupu, okres)

    # Miesiąc kwartalnika niesie w ewidencji tylko swoje wiersze, bez P_39: nadwyżka do przeniesienia to
    # pole deklaracji kwartalnej, a ta czyta własny poprzedni kwartał w `zbierz_kwartal`.
    if not z_nadwyzka:
        p_39, p_39_powod = None, f"P_39 za {okres} nie był zbierany w tym odczycie (tylko ewidencja)."
    elif kwartalny:
        p_39, p_39_powod = None, f"P_39 za {okres} należy do deklaracji kwartalnej, a nie do miesiąca."
    else:
        p_39, p_39_powod = _p39_okresu(conn, cfg, okres, _miesiac_przed(okres))

    # Korekta (CelZlozenia 2): za okres istnieje złożenie JPK_V7M przyjęte przez urząd — próba
    # programu na bramkę prod (ta sama, z której czyta odmowę `jpk.juz_przyjeta`; kwotę korekty niesie
    # wiersz rejestru, patrz `nadplata_korekty`) albo
    # odnotowane ręcznie (`zlozenia dodaj --kanal inny --rodzaj JPK_V7M`). Ten sam warunek na rodzaj co
    # w `uslugi.zaleglosci`. Okres bez złożenia to złożenie pierwotne (1).
    zlozone = bool(przyjete_proby_programu(conn, okres, "proba_wysylki_jpk")) or (
        conn.execute(
            f"SELECT 1 FROM v_zlozenie WHERE ({WARUNEK_JPK}) "
            "AND okres = ? AND status = 'przyjete' LIMIT 1",
            (okres,),
        ).fetchone()
        is not None
    )

    return DaneOkresuJPK(
        okres=okres,
        sprzedaz=tuple(sprzedaz),
        zakup=tuple(zakup),
        p_39_nadwyzka_z_poprzedniej=p_39,
        p_39_powod=p_39_powod,
        cel_zlozenia=2 if zlozone else 1,
        zwrot_termin=zwrot_termin,
        odmowy_pozycji=odmowy_pozycji,
        uwagi_pozycji=(*uwagi_pozycji, *uwagi_mk),
        zaplacone_mpp=zaplacone_mpp,
        zakupy_bez_znacznika_mpp=zakupy_bez_znacznika_mpp,
        obnizenie_108d=_ma_obnizenie(conn, okres),
        korekty_vat_zakupu=tuple((int(w["faktura_zakupu_id"]), _vat_zakupu_ujety(conn, w)) for w in wiersze_dopisane),
    )


#: Miesiące każdego kwartału kalendarzowego — kwartał VAT nigdy nie
#: przechodzi między latami (IV kwartał to 10-12), więc wystarczą numery.
_KWARTALY = ((1, 2, 3), (4, 5, 6), (7, 8, 9), (10, 11, 12))

#: Ostatnie miesiące kwartałów — tylko dla nich plik JPK_V7K niesie
#: deklarację kwartalną (art. 99 ust. 2 ustawy o VAT; schemat JPK_V7K(3)
#: ma `Deklaracja` z minOccurs="0" i element `Kwartal` w jej nagłówku).
_MIESIACE_DEKLARACJI = (3, 6, 9, 12)


#: Pary pól FA(3) faktury: VAT w walucie faktury (`P_14_x`) i ten sam VAT w złotych (`P_14_xW`), przeliczony według
#: art. 106e ust. 11 ustawy o VAT. Stawka podstawowa, obniżona pierwsza, obniżona druga i ryczałt taksówek.
_PARY_VAT_FA3: tuple[tuple[str, str], ...] = (
    ("P_14_1", "P_14_1W"),
    ("P_14_2", "P_14_2W"),
    ("P_14_3", "P_14_3W"),
    ("P_14_4", "P_14_4W"),
)


def _tekst_fa3(korzen: etree._Element, nazwa: str) -> str | None:
    wezly = korzen.xpath(f"//*[local-name()='{nazwa}']")
    if not wezly or wezly[0].text is None:
        return None
    return wezly[0].text.strip()


def _vat_faktury_pln(waluta: str, vat: object, sciezka_xml: str | None) -> Decimal | None:
    """VAT faktury zakupu w złotych, czyli w tej samej jednostce co `/VAT/` komunikatu przelewu. Faktura w PLN niesie
    go w `faktura_zakupu.vat`. Faktura w walucie obcej: suma pól `P_14_xW` z jej XML, bo tylko tam jest VAT w złotych
    z kursem z art. 31a (nie kurs dekretu ani kurs PIT). Gdy złotych nie ma (brak pliku, brak `P_14_xW` przy niezerowym
    `P_14_x`, niepoprawna kwota), zwraca `None`: program nie przelicza kursem, tylko zostawia zapłatę nierozstrzygniętą."""
    kwota = _dec(vat)
    if (waluta or "").strip().upper() == "PLN" or kwota == _ZERO:
        return kwota
    if not sciezka_xml:
        return None
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        korzen = etree.parse(sciezka_xml, parser).getroot()
    except (OSError, etree.XMLSyntaxError):
        return None
    suma = _ZERO
    znaleziono = False
    try:
        for walutowe, pln in _PARY_VAT_FA3:
            tekst_pln = _tekst_fa3(korzen, pln)
            if tekst_pln is not None:
                suma += Decimal(tekst_pln)
                znaleziono = True
                continue
            tekst_walutowy = _tekst_fa3(korzen, walutowe)
            if tekst_walutowy is not None and Decimal(tekst_walutowy) != _ZERO:
                return None
    except InvalidOperation:
        return None
    return suma if znaleziono else None


def _vat_faktury_mpp(conn: sqlite3.Connection) -> dict[int, Decimal | None]:
    """VAT w złotych każdej faktury zakupu z zapłatą oznaczoną MPP (`zaplata_mpp = 1`); `None`, gdy go nie da się ustalić."""
    return {
        fid: _vat_faktury_pln(waluta, vat, sciezka)
        for fid, waluta, vat, sciezka in conn.execute(
            "SELECT f.id, f.waluta, f.vat, f.sciezka_xml FROM wyciag_pozycja w "
            "JOIN faktura_zakupu f ON f.id = w.faktura_zakupu_id WHERE w.zaplata_mpp = 1"
        ).fetchall()
    }


def _rozdziel_vat_przelewu(
    vat_w_opisie: Decimal | None, faktury: list[tuple[int, Decimal | None]]
) -> tuple[dict[int, Decimal], set[int]]:
    """Podział `/VAT/` jednego przelewu między jego faktury zakupu oznaczone MPP. `faktury` to pary (id faktury,
    VAT w złotych albo `None`, gdy nieznany). Zwraca VAT przypisany każdej fakturze i zbiór faktur bez przypisania.
    Przelew niesie jedno `/VAT/` na cały przelew, więc nie wolno przypisać go w całości każdej fakturze:
    - `/VAT/` równy VAT jednej faktury z przelewu idzie tylko do niej; pozostałe nie dostają VAT,
    - `/VAT/` równy sumie VAT wszystkich faktur z przelewu: każda dostaje swój VAT,
    - w każdym innym przypadku (także bez `/VAT/`, albo gdy VAT którejś faktury jest nieznany) żadna nie dostaje VAT.
    Dwie faktury o tym samym VAT równym `/VAT/` to niejednoznaczność: program nie zgaduje, którą z nich wybrać."""
    if vat_w_opisie is None or not faktury:
        return {}, {fid for fid, _ in faktury}
    pasujace = [fid for fid, vat in faktury if vat is not None and vat == vat_w_opisie]
    if len(pasujace) == 1:
        przypisany = {pasujace[0]: vat_w_opisie}
        return przypisany, {fid for fid, _ in faktury if fid != pasujace[0]}
    znane = [(fid, vat) for fid, vat in faktury if vat is not None]
    if len(znane) == len(faktury) and sum((vat for _, vat in znane), _ZERO) == vat_w_opisie:
        return dict(znane), set()
    return {}, {fid for fid, _ in faktury}


def _przydzialy_mpp(
    conn: sqlite3.Connection,
) -> tuple[dict[int, Decimal], dict[int, Decimal | None], set[int]]:
    """Przydziały rozdziału zakupu (`wyciag_pozycja_przypisanie_zakup`) oceniane jak zapłaty z ich przelewu, bo
    przelew jest jeden, a faktur wiele. Zwraca: VAT przypisany MPP każdej fakturze (`_rozdziel_vat_przelewu`), VAT w
    złotych faktur z przypisaniem i zbiór faktur, których zapłata nie rozstrzyga progu. Przydział z `zaplata_mpp`
    NULL idzie do tego zbioru tak jak pojedyncza zapłata; przydział `0` nie wchodzi nigdzie (zapłata poza MPP)."""
    grupy: dict[int, list[tuple[int, Decimal | None]]] = {}
    opisy: dict[int, str] = {}
    bez: set[int] = set()
    for pozycja_id, fid, mpp, opis, waluta, vat, sciezka in conn.execute(
        "SELECT a.pozycja_id, a.faktura_zakupu_id, a.zaplata_mpp, p.opis, f.waluta, f.vat, f.sciezka_xml "
        "FROM wyciag_pozycja_przypisanie_zakup AS a "
        "JOIN wyciag_pozycja AS p ON p.id = a.pozycja_id "
        "JOIN faktura_zakupu AS f ON f.id = a.faktura_zakupu_id "
        "ORDER BY a.pozycja_id, a.faktura_zakupu_id"
    ).fetchall():
        if mpp is None:
            bez.add(fid)
        elif mpp == 1:
            grupy.setdefault(pozycja_id, []).append((fid, _vat_faktury_pln(waluta, vat, sciezka)))
            opisy[pozycja_id] = opis or ""
    przypisany: dict[int, Decimal] = {}
    vat_faktur: dict[int, Decimal | None] = {}
    for pozycja_id, faktury in grupy.items():
        przelew_vat, nieprzypisane = _rozdziel_vat_przelewu(kwota_vat_w_opisie(opisy[pozycja_id]), faktury)
        for fid, wartosc in przelew_vat.items():
            przypisany[fid] = przypisany.get(fid, _ZERO) + wartosc
        bez.update(nieprzypisane)
        vat_faktur.update(faktury)
    return przypisany, vat_faktur, bez


#: Para (zapłaty MPP, zakupy bez rozstrzygnięcia progu) liczona raz na okres albo raz na kwartał.
ParaMpp = tuple[tuple[ZaplataMpp, ...], tuple[int, ...]]


def _mpp_faktur(conn: sqlite3.Connection) -> ParaMpp:
    """Para (zaplacone_mpp, zakupy_bez_znacznika_mpp) z jednego przejścia po historii zapłat: `_vat_faktury_mpp`
    i `_przydzialy_mpp` idą raz, a nie osobno dla każdego wołającego. Nie zawęża do faktur okresu, bo zmieniłoby to
    podział `/VAT/` między miesiące kwartału."""
    vat_faktury = _vat_faktury_mpp(conn)
    przypisany, vat_przydzialow, przydzialy_bez = _przydzialy_mpp(conn)
    return (
        _zaplaty_mpp(conn, vat_faktury, przypisany, vat_przydzialow),
        _zakupy_bez_znacznika_mpp(conn, vat_faktury, przydzialy_bez),
    )


def _zaplaty_mpp(
    conn: sqlite3.Connection,
    vat_faktury: dict[int, Decimal | None],
    przypisany: dict[int, Decimal],
    vat_przydzialow: dict[int, Decimal | None],
) -> tuple[ZaplataMpp, ...]:
    """Faktury zakupu zapłacone w MPP z VAT przelanym w MPP, z zapłat bezpośrednich (`wyciag_pozycja.faktura_zakupu_id`,
    `zaplata_mpp = 1`) i z przydziałów rozdziału (`_przydzialy_mpp`). Suma podpól `/VAT/` opisów porównana z VAT
    faktury w złotych. Kwota przelewu nie jest VAT-em (przelew MPP idzie brutto), więc się jej nie bierze. Linia bez
    `/VAT/` nie wchodzi tu: jej faktura jest w `_zakupy_bez_znacznika_mpp`. Faktura w walucie obcej bez VAT w złotych
    też nie wchodzi tu: nie ma z czym porównać kwoty z `/VAT/`."""
    vat_mpp: dict[int, Decimal] = {}
    for fid, opis in conn.execute(
        "SELECT faktura_zakupu_id, opis FROM wyciag_pozycja WHERE zaplata_mpp = 1 AND faktura_zakupu_id IS NOT NULL"
    ).fetchall():
        kwota_vat = kwota_vat_w_opisie(opis or "")
        if kwota_vat is not None:
            vat_mpp[fid] = vat_mpp.get(fid, _ZERO) + kwota_vat
    for fid, czesc in przypisany.items():
        vat_mpp[fid] = vat_mpp.get(fid, _ZERO) + czesc
    wynik: list[ZaplataMpp] = []
    for fid in sorted(vat_mpp):
        # Przydział ma pierwszeństwo przed zapłatą bezpośrednią: jego VAT faktury jest ten z `_przydzialy_mpp`.
        vat_fakt = vat_przydzialow[fid] if fid in przypisany else vat_faktury.get(fid)
        if vat_fakt is not None:
            wynik.append(ZaplataMpp(fid, vat_mpp[fid], vat_fakt))
    return tuple(wynik)


def _zakupy_bez_znacznika_mpp(
    conn: sqlite3.Connection,
    vat_faktury: dict[int, Decimal | None],
    przydzialy_bez: set[int],
) -> tuple[int, ...]:
    """Faktury zakupu, których zapłata nie rozstrzyga progu: bez znacznika (`zaplata_mpp IS NULL`) albo oznaczona
    MPP bez podpola `/VAT/` w opisie wyciągu albo faktura w walucie obcej bez VAT w złotych. Dotyczy to zapłat
    bezpośrednich i przydziałów rozdziału (`_przydzialy_mpp`)."""
    bez: set[int] = {
        fid
        for (fid,) in conn.execute(
            "SELECT DISTINCT faktura_zakupu_id FROM wyciag_pozycja "
            "WHERE zaplata_mpp IS NULL AND faktura_zakupu_id IS NOT NULL"
        ).fetchall()
    }
    for fid, opis in conn.execute(
        "SELECT faktura_zakupu_id, opis FROM wyciag_pozycja WHERE zaplata_mpp = 1 AND faktura_zakupu_id IS NOT NULL"
    ).fetchall():
        if kwota_vat_w_opisie(opis or "") is None:
            bez.add(fid)
    bez.update(fid for fid, vat in vat_faktury.items() if vat is None)
    bez.update(przydzialy_bez)
    return tuple(sorted(bez))


def _ma_obnizenie(conn: sqlite3.Connection, klucz: str) -> bool:
    """Czy deklaracja za `klucz` ('RRRR-MM') ma zapisane obniżenie z art. 108d."""
    return conn.execute(
        "SELECT 1 FROM obnizenie_zobowiazania_vat WHERE okres = ?", (klucz,)
    ).fetchone() is not None


def zapisane_obnizenie(conn: sqlite3.Connection, okres: str) -> Decimal:
    """S z art. 108d za deklarację `okres` (kwartał: ostatni miesiąc kwartału). 0, gdy wpisu nie ma."""
    wiersz = conn.execute(
        "SELECT obnizenie FROM obnizenie_zobowiazania_vat WHERE okres = ?", (okres,)
    ).fetchone()
    return _ZERO if wiersz is None else Decimal(wiersz[0])


def nalezny_vat_po_obnizeniu(conn: sqlite3.Connection, okres: str, p_51: Decimal) -> Decimal:
    """Należność VAT do zapłaty za `okres` po obniżeniu z art. 108d: P_51 minus zapisane S, nie mniej niż 0.
    Ta sama kwota idzie do zaległości, danych do płatności i „ile odłożyć”. P_51 w pliku JPK zostaje bez zmian.
    Wpis liczony z innego Z odmawia: S nie pasuje do bieżącego P_51, więc nie można go wziąć po cichu."""
    zobowiazanie = conn.execute(
        "SELECT zobowiazanie FROM obnizenie_zobowiazania_vat WHERE okres = ?", (okres,)
    ).fetchone()
    if zobowiazanie is not None and Decimal(zobowiazanie[0]) != p_51:
        raise NieprawidloweDaneError(
            f"Obniżenie za {okres} liczy się z Z = {zobowiazanie[0]} zł, a P_51 wynosi {p_51} zł: wpis jest do "
            "przeliczenia. Najpierw wygeneruj JPK za ten okres ponownie, bo zapisany P_51 może pochodzić z wcześniejszych "
            "danych. Jeśli Z nadal się nie zgadza, usuń wpis poleceniem obnizenie-usun i wpisz go ponownie z bieżącą kwotą.",
            kod=KOD_OBNIZENIE_NIEAKTUALNE,
        )
    return max(p_51 - zapisane_obnizenie(conn, okres), _ZERO)


def _miesiace_kwartalu(okres: str) -> tuple[str, str, str]:
    """Trzy miesiące 'YYYY-MM' kwartału, do którego należy `okres`."""
    rok, miesiac = (int(x) for x in okres.split("-"))
    poczatek, srodek, koniec = _KWARTALY[(miesiac - 1) // 3]
    return (f"{rok}-{poczatek:02d}", f"{rok}-{srodek:02d}", f"{rok}-{koniec:02d}")


def _ostatni_miesiac_poprzedniego_kwartalu(okres: str) -> str:
    """Ostatni miesiąc kwartału poprzedzającego kwartał `okres` — miesiąc,
    za który złożono poprzednią deklarację kwartalną (P_39 = jej P_62)."""
    rok, miesiac = (int(x) for x in okres.split("-"))
    poprzedni = _KWARTALY[(miesiac - 1) // 3 - 1 if miesiac > 3 else 3][2]
    if miesiac <= 3:
        rok -= 1
    return f"{rok}-{poprzedni:02d}"


def okres_poprzedni_deklaracji(conn: sqlite3.Connection, okres: str, od_dzialalnosci: date) -> str:
    """Okres, którego deklaracja niesie P_39 za `okres`: ostatni miesiąc poprzedniego kwartału przy metodzie
    kwartalnej (JPK_V7K), miesiąc przed `okres` przy miesięcznej (JPK_V7M). Ta sama reguła co w `zbierz` i `zbierz_kwartal`."""
    _sprawdz_okres_wpisu(okres)
    if podatki_profil.jpk_kwartalny(conn, okres, od_dzialalnosci) is True:
        return _ostatni_miesiac_poprzedniego_kwartalu(okres)
    return _miesiac_przed(okres)


@dataclass(frozen=True)
class DaneKwartaluV7K:
    """Dane JEDNEGO pliku JPK_V7K za miesiąc `okres`.

    Plik kwartalnego podatnika niesie ewidencję za TEN miesiąc (`miesiac`
    — z niej też sumy kontrolne `SprzedazCtrl`/`ZakupCtrl`), a deklarację
    za CAŁY kwartał (`kwartal_dane` — kwoty P_xx z trzech miesięcy
    kwartału) tylko wtedy, gdy `okres` jest ostatnim miesiącem kwartału
    (`z_deklaracja`); art. 99 ust. 2 i 3 ustawy o VAT."""

    okres: str
    kwartal: int
    z_deklaracja: bool
    #: Ewidencja pliku i sumy kontrolne — wiersze miesiąca `okres`.
    miesiac: DaneOkresuJPK
    #: Kwoty deklaracji kwartalnej — wiersze trzech miesięcy kwartału
    #: (suma kwot wychodzi z właściwości P_xx `DaneOkresuJPK`).
    kwartal_dane: DaneOkresuJPK

    @property
    def cel_zlozenia(self) -> int:
        """CelZlozenia (P_7) całego pliku — decyzja o korekcie dotyczy
        pliku za okres, więc czytana raz, z `kwartal_dane`."""
        return self.kwartal_dane.cel_zlozenia

    @property
    def odmowy_pliku(self) -> tuple[str, ...]:
        """Odmowy pozycji, które trafiają do TEGO pliku. Deklaracja za ostatni miesiąc kwartału liczy cały
        kwartał, więc jej odmowy są z trzech miesięcy. Plik za pozostały miesiąc niesie tylko własną ewidencję,
        więc odmowa z innego miesiąca kwartału do niego nie należy."""
        return self.kwartal_dane.odmowy_pozycji if self.z_deklaracja else self.miesiac.odmowy_pozycji

    @property
    def uwagi_pliku(self) -> tuple[str, ...]:
        """Uwagi informacyjne z tego samego zakresu miesięcy co `odmowy_pliku`."""
        return self.kwartal_dane.uwagi_pozycji if self.z_deklaracja else self.miesiac.uwagi_pozycji


def zbierz_kwartal(
    conn: sqlite3.Connection,
    okres: str,
    *,
    korekty: Mapping[str, KorektyZakupu] | None = None,
    zwrot_termin: str | None = None,
    cfg: Konfiguracja | None = None,
) -> DaneKwartaluV7K:
    """Zbiera dane pliku JPK_V7K za miesiąc `okres` ('YYYY-MM').

    Kwoty deklaracji kwartalnej to sumy ewidencji TRZECH miesięcy
    kwartału — zaokrąglane do pełnych złotych dopiero na poziomie pola
    P_xx (ten sam wzór co dla V7M; zaokrąglanie sum miesięcznych
    oddzielnie dałoby inną kwotę deklaracji niż kwartał rozliczony
    naraz). P_39 czyta P_62 poprzedniej DEKLARACJI, czyli pliku za
    ostatni miesiąc kwartału poprzedniego: z `jpk_v7k_deklaracja`
    (z_deklaracja = 1), a gdy podatnik przeszedł na kwartał właśnie od
    tego kwartału (art. 99 ust. 3) i ostatnia deklaracja była
    miesięczna — z `jpk_v7m_deklaracja` za ten sam miesiąc. Korekta
    (CelZlozenia 2): za okres istnieje złożenie JPK_V7K przyjęte przez
    urząd (`v_zlozenie`: wysyłka produkcyjna programu albo złożenie
    odnotowane ręcznie, ten sam warunek na rodzaj co w `uslugi
    .zaleglosci`). Plik za miesiąc 1 albo 2 nie ma deklaracji: zbiera tylko własny miesiąc, a jego `kwartal_dane`
    nie jest sumą kwartału."""
    conn.row_factory = sqlite3.Row

    miesiace = _miesiace_kwartalu(okres)
    korekty_miesiecy = korekty or {}
    rok, miesiac = (int(x) for x in okres.split("-"))
    kwartal = (miesiac - 1) // 3 + 1
    z_deklaracja = miesiac in _MIESIACE_DEKLARACJI
    # Deklaracja (miesiąc 3) sumuje trzy miesiące, więc odmowa z każdego z nich jest odmową deklaracji. Plik za miesiąc 1
    # albo 2 niesie tylko własną ewidencję (`DaneKwartaluV7K.odmowy_pliku`), więc odmowa miesiąca, którego ten plik nie
    # niesie (np. dostawa wchodząca w miesiącu 3), nie może go odmówić.
    miesiace_pliku: tuple[str, ...] = miesiace if z_deklaracja else (okres,)
    mpp = _mpp_faktur(conn)
    dane_miesiecy = [
        zbierz(conn, m, korekty=korekty_miesiecy.get(m, BRAK_KOREKT), z_nadwyzka=False, mpp=mpp)
        for m in miesiace_pliku
    ]
    miesiac_dane = dane_miesiecy[miesiace_pliku.index(okres)]

    # Deklaracja kwartalna niesie P_39 z poprzedniego kwartału (art. 99 ust. 3 i 4): z V7K z_deklaracja = 1,
    # a po przejściu z metody miesięcznej z V7M za ostatni miesiąc tego kwartału. Brak obu: wpis, a bez wpisu P_39
    # jest nieznane i odmawia dopiero odczyt kwoty deklaracji. Plik bez deklaracji P_39 nie potrzebuje.
    if z_deklaracja:
        p_39, p_39_powod = _p39_okresu(conn, cfg, okres, _ostatni_miesiac_poprzedniego_kwartalu(okres))
    else:
        p_39, p_39_powod = None, (
            "P_39 należy do deklaracji kwartalnej (ostatni miesiąc kwartału), a ten plik jej nie niesie."
        )

    # Korekta (CelZlozenia 2) dotyczy PLIKU za okres — także pliku
    # z samą ewidencją (miesiące 1 i 2 kwartału podlegają korekcie
    # osobno).
    zlozone = bool(przyjete_proby_programu(conn, okres, "proba_wysylki_jpk_v7k")) or (
        conn.execute(
            f"SELECT 1 FROM v_zlozenie WHERE ({WARUNEK_JPK_V7K}) "
            "AND okres = ? AND status = 'przyjete' LIMIT 1",
            (okres,),
        ).fetchone()
        is not None
    )

    # Wiersz spisu z natury (K_33) każdego miesiąca wchodzi do ewidencji kwartału razem z pozostałymi wierszami.
    # Bez deklaracji zostaje sam miesiąc `okres`, więc `kwartal_dane` nie jest sumą kwartału.
    # Czytają ją tylko wywołania dla miesiąca 3 (deklaracja).
    kwartal_dane = DaneOkresuJPK(
        okres=okres,
        sprzedaz=tuple(w for d in dane_miesiecy for w in d.sprzedaz),
        zakup=tuple(w for d in dane_miesiecy for w in d.zakup),
        p_39_nadwyzka_z_poprzedniej=p_39,
        p_39_powod=p_39_powod,
        cel_zlozenia=2 if zlozone else 1,
        zwrot_termin=zwrot_termin,
        odmowy_pozycji=tuple(o for d in dane_miesiecy for o in d.odmowy_pozycji),
        uwagi_pozycji=tuple(u for d in dane_miesiecy for u in d.uwagi_pozycji),
        # Zakup dopisany po decyzji (art. 91 ust. 7d) trafia do kwartału jako wiersz zbiorczy bez faktury, więc jego
        # udział MPP idzie z tej listy, tak jak w miesięcznym pliku.
        korekty_vat_zakupu=tuple(p for d in dane_miesiecy for p in d.korekty_vat_zakupu),
        zaplacone_mpp=mpp[0],
        zakupy_bez_znacznika_mpp=mpp[1],
        # Deklaracja kwartalna niesie jeden wpis obniżenia, klucz to ostatni miesiąc kwartału.
        obnizenie_108d=_ma_obnizenie(conn, miesiace[2]),
    )
    return DaneKwartaluV7K(
        okres=okres,
        kwartal=kwartal,
        z_deklaracja=z_deklaracja,
        miesiac=miesiac_dane,
        kwartal_dane=kwartal_dane,
    )


def przyjete_proby_programu(conn: sqlite3.Connection, okres: str, tabela: str) -> list[sqlite3.Row]:
    """Próby wysyłki za `okres` na bramkę produkcyjną, które urząd przyjął: wynik `wyslane` (przyjęta bez
    UPO) albo `przetworzone`, także zamknięte ręcznie z numerem. To jedno źródło przyjęcia dla generatora
    (CelZlozenia 2) i odmowy `jpk.juz_przyjeta`. Najnowsza pierwsza. `tabela` to nazwa z tych
    stałych: `proba_wysylki_jpk` (V7M) albo `proba_wysylki_jpk_v7k` (V7K)."""
    # Kursor, a nie połączenie: `row_factory` na połączeniu zmieniałby odczyty wołającego poza tą funkcją.
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    return kursor.execute(
        f"SELECT id, skrot_pliku, p_51_do_zaplaty, rozpoczeto_ts, sciezka_xml_wysylki FROM {tabela} "
        "WHERE okres = ? AND srodowisko = 'prod' AND zakonczono_ts IS NOT NULL "
        "AND wynik IN ('wyslane', 'przetworzone') ORDER BY id DESC",
        (okres,),
    ).fetchall()


def nadplata_korekty(
    conn: sqlite3.Connection, okres: str, p_51_korekty: Decimal, *, kwartalny: bool = False
) -> Decimal | None:
    """Nadpłata z korekty JPK_V7: P_51 ostatniego przyjętego pliku minus P_51 korekty, najmniej zero.

    Kwotę bierze się z wiersza rejestru złożeń (`jpk_v7m_wysylka` albo `jpk_v7k_wysylka`) przyjętego pliku
    na bramce `prod`, a nie z próby: próba sprzed zapisu P_51 ma NULL, a wiersz rejestru tego samego złożenia
    ma kwotę. P_53 nadpłatą nie jest: to nadwyżka naliczonego, która przechodzi na następny okres albo do zwrotu.
    `None`, gdy kwoty złożonego pliku program nie zna: złożono go poza programem, przed migracją 0294 albo
    z wierszem bez P_51. Program nie zgaduje kwoty z innego źródła."""
    tabela_wysylki, warunek = (
        ("jpk_v7k_wysylka", WARUNEK_JPK_V7K) if kwartalny else ("jpk_v7m_wysylka", WARUNEK_JPK)
    )
    wyslany = conn.execute(
        f"SELECT p_51_do_zaplaty, wyslano_ts FROM {tabela_wysylki} "
        "WHERE okres = ? AND srodowisko = 'prod' AND status IN ('wyslane', 'przetworzone') "
        "ORDER BY id DESC LIMIT 1",
        (okres,),
    ).fetchone()
    if wyslany is None or wyslany[0] is None:
        return None
    if _zlozenie_spoza_programu_po(conn, okres, kwartalny=kwartalny, rozpoczeto_ts=wyslany[1], od_dnia=False):
        return None
    return max(_dec(wyslany[0]) - p_51_korekty, _ZERO)


def _zlozenie_spoza_programu_po(
    conn: sqlite3.Connection, okres: str, *, kwartalny: bool, rozpoczeto_ts: str, od_dnia: bool
) -> bool:
    """Czy za `okres` złożono poza programem złożenie przyjęte, późniejsze niż wysyłka `rozpoczeto_ts`. Taka korekta
    przejmuje P_51 i P_62 przyjętego pliku, więc jego kwota nie wchodzi do P_39.

    `od_dnia=True` porównuje same daty: złożenie tego samego dnia co wysyłka liczy się jako późniejsze. `od_dnia=False`
    zostaje przy dawnym porównaniu znaczników czasu (`nadplata_korekty`). Tam zmiana zamieniłaby nadpłatę na nieznaną
    (`None`) i wymusiła uzasadnienie, więc to osobna decyzja prowadzącego."""
    warunek = WARUNEK_JPK_V7K if kwartalny else WARUNEK_JPK
    porownanie = "substr(zlozono, 1, 10) >= substr(?, 1, 10)" if od_dnia else "zlozono > ?"
    return (
        conn.execute(
            f"SELECT 1 FROM v_zlozenie WHERE ({warunek}) AND zrodlo_wiersza <> 'jpk' "
            f"AND okres = ? AND status = 'przyjete' AND {porownanie} LIMIT 1",
            (okres, rozpoczeto_ts),
        ).fetchone()
        is not None
    )


@dataclass(frozen=True)
class PolaPrzyjetegoPliku:
    """Sekcja deklaracji pliku JPK, który urząd przyjął za `okres`, czytana z pliku, a nie ze szkicu.

    `pola` to `None`, gdy pliku nie da się odczytać: brak zapisanej ścieżki, brak pliku, skrót inny niż zapisany przy
    wysyłce albo uszkodzony XML. Wtedy `powod` mówi, co poszło nie tak, a `nazwa` to nazwa pliku z próby (jeśli jest).
    `pozniejsze_zlozenie` znaczy, że po tej wysyłce złożono poza programem złożenie przyjęte: wtedy kwota z tego
    pliku nie wchodzi do P_39 i pierwszeństwo ma wpis człowieka."""

    okres: str
    nazwa: str
    pola: Mapping[str, Decimal] | None
    powod: str
    pozniejsze_zlozenie: bool

    @property
    def liczy_sie(self) -> bool:
        """Czy kwota z pliku wchodzi do P_39 następnego okresu."""
        return self.pola is not None and not self.pozniejsze_zlozenie


# Pola deklaracji, które są tekstem (uzasadnienie korekty, rodzaj zobowiązania), a nie kwotą. Pomijane przy odczycie.
POLA_TEKSTOWE_DEKLARACJI = frozenset({"P_61", "P_ORDZU"})


def pola_przyjetego_pliku(
    conn: sqlite3.Connection, okres: str, tabela: str, *, cfg: Konfiguracja | None = None
) -> PolaPrzyjetegoPliku | None:
    """Sekcja deklaracji najnowszego przyjętego pliku za `okres` (`tabela` jak w `przyjete_proby_programu`).

    `None`, gdy urząd niczego nie przyjął, albo gdy plik V7K nie ma sekcji `Deklaracja` (plik za miesiąc 1 albo 2
    kwartału): wtedy próba jest pomijana. Plik czyta się z zapisanej przy wysyłce ścieżki i wpuszcza tylko przy zgodnym
    SHA-256 (`skrot_pliku`). Gdy pod tą ścieżką go nie ma, a `cfg` jest podane, szuka się pliku o tej samej nazwie w
    `20_BIEZACE/{rok}/jpk`, czyli tam, gdzie generator go zapisuje. Bez `cfg` nie szuka się w katalogu bieżącym.
    Brak elementu w sekcji deklaracji to zero (`.get(nazwa, 0)` u wołającego)."""
    wiersze = przyjete_proby_programu(conn, okres, tabela)
    if not wiersze:
        return None
    wiersz = wiersze[0]
    kwartalny = tabela == "proba_wysylki_jpk_v7k"
    pozniejsze = _zlozenie_spoza_programu_po(
        conn, okres, kwartalny=kwartalny, rozpoczeto_ts=wiersz["rozpoczeto_ts"], od_dnia=True
    )
    zapisana = wiersz["sciezka_xml_wysylki"]
    if not zapisana:
        return PolaPrzyjetegoPliku(
            okres=okres,
            nazwa="",
            pola=None,
            powod=(
                f"Za {okres} urząd przyjął plik, ale próba nie ma zapisanej ścieżki (wysłana przed jej zapisem), "
                "więc nie wiadomo, jaką kwotę P_62 ma."
            ),
            pozniejsze_zlozenie=pozniejsze,
        )
    nazwa = zapisana.replace("\\", "/").rsplit("/", 1)[-1]
    sciezka = Path(zapisana)
    if not sciezka.is_file() and cfg is not None:
        kandydat = cfg.sciezka("biezace") / okres[:4] / "jpk" / nazwa
        if kandydat.is_file():
            sciezka = kandydat
    if not sciezka.is_file():
        gdzie = f" ani w 20_BIEZACE/{okres[:4]}/jpk" if cfg is not None else ""
        return PolaPrzyjetegoPliku(
            okres=okres,
            nazwa=nazwa,
            pola=None,
            powod=f"Za {okres} urząd przyjął plik {nazwa}, którego nie ma pod zapisaną ścieżką{gdzie}.",
            pozniejsze_zlozenie=pozniejsze,
        )
    bajty = sciezka.read_bytes()
    skrot = wiersz["skrot_pliku"]
    if skrot is None or hashlib.sha256(bajty).hexdigest() != skrot:
        return PolaPrzyjetegoPliku(
            okres=okres,
            nazwa=nazwa,
            pola=None,
            powod=f"Plik {nazwa} za {okres} ma inny skrót niż zapisany przy wysyłce: został zmieniony albo podmieniony.",
            pozniejsze_zlozenie=pozniejsze,
        )
    nieczytelny = PolaPrzyjetegoPliku(
        okres=okres,
        nazwa=nazwa,
        pola=None,
        powod=f"Plik {nazwa} za {okres} nie daje się odczytać jako deklaracja JPK.",
        pozniejsze_zlozenie=pozniejsze,
    )
    try:
        korzen = etree.fromstring(bajty)
    except etree.XMLSyntaxError:
        return nieczytelny
    deklaracje = korzen.xpath("//*[local-name()='Deklaracja']")
    if not deklaracje:
        # Plik V7K za miesiąc 1 albo 2 kwartału nie ma deklaracji. Plik V7M bez deklaracji jest uszkodzony.
        return None if kwartalny else nieczytelny
    try:
        pola = {
            etree.QName(element).localname: Decimal(element.text or "0")
            for element in deklaracje[0].xpath(".//*[starts-with(local-name(), 'P_')]")
            if etree.QName(element).localname not in POLA_TEKSTOWE_DEKLARACJI
        }
    except InvalidOperation:
        return nieczytelny
    return PolaPrzyjetegoPliku(okres=okres, nazwa=nazwa, pola=pola, powod="", pozniejsze_zlozenie=pozniejsze)


def przyjety_plik_poprzedniego(
    conn: sqlite3.Connection, cfg: Konfiguracja | None, poprzedni: str
) -> PolaPrzyjetegoPliku | None:
    """Przyjęty plik, z którego bierze się P_62 za `poprzedni`: najpierw V7K (deklaracja kwartalna), potem V7M."""
    for tabela in ("proba_wysylki_jpk_v7k", "proba_wysylki_jpk"):
        przyjety = pola_przyjetego_pliku(conn, poprzedni, tabela, cfg=cfg)
        if przyjety is not None:
            return przyjety
    return None
