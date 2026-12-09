"""Zbieranie i wyliczanie danych okresu dla JPK_V7M z `rejestr_vat_*`
`jpk` jest CZYSTYM KONSUMENTEM —
czyta `rejestr_vat_sprzedaz`/`rejestr_vat_zakup`, nigdy nie pisze do nich
ani do `kpir_wpis`.

Mapowanie K_xx (ewidencja, `rejestr_vat`) -> P_xx (deklaracja) i wzory
wyliczeniowe P_37..P_62 wprost z adnotacji `JPK_V7M(3)_schemat.xsd`
(cytowane w docstringach niżej) — scenariusz ograniczony do sprzedaży i
zakupu krajowego oraz importu usług (K_27-K_30, migracja 0050;
planu: B2B/B2G, bez WDT/eksportu/importu towarów/marży/kas rejestrujących),
więc pola tych procedur (P_11-P_36 poza P_13/15/17/19/27-30, P_40-P_47 poza
P_41/P_43) zawsze wychodzą zerowe/pominięte."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.faktury.model import prefiks_vat_ue

_ZERO = Decimal("0")
_ZLOTY = Decimal("1")


def pole_deklaracji(kwota: Decimal) -> Decimal:
    """Kwota pola P_xx deklaracji w pełnych złotych: końcówki poniżej 50 gr
    pomija się, od 50 gr podwyższa (art. 63 Ordynacji podatkowej; broszura
    MF „JPK_VAT z deklaracją”, uwagi ogólne pkt 7). Ewidencja (K_xx) zostaje w
    groszach."""
    return kwota.quantize(_ZLOTY, rounding=ROUND_HALF_UP)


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
    #: Import usług (migracja 0050): `KodKrajuNadaniaTIN` usługodawcy z UE i
    #: oznaczenie BFK (faktura spoza KSeF zamiast numeru KSeF albo OFF).
    kod_kraju_tin: str | None = None
    bfk: bool = False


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
    bfk: bool = False


@dataclass(frozen=True)
class DaneOkresuJPK:
    okres: str
    sprzedaz: tuple[WierszSprzedazy, ...]
    zakup: tuple[WierszZakupu, ...]
    p_39_nadwyzka_z_poprzedniej: Decimal
    #: `CelZlozenia` (P_7): 1 = złożenie pierwotne, 2 = korekta okresu, za który
    #: istnieje złożenie przyjęte przez urząd (`zbierz` ustala to z `v_zlozenie`).
    cel_zlozenia: int = 1

    # --- Ewidencja: sumy per K_xx (SprzedazCtrl/ZakupCtrl) ---

    @property
    def k_10(self) -> Decimal:
        return sum((w.kwoty.get("k_10", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_13(self) -> Decimal:
        return sum((w.kwoty.get("k_13", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_15(self) -> Decimal:
        return sum((w.kwoty.get("k_15", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_16(self) -> Decimal:
        return sum((w.kwoty.get("k_16", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_17(self) -> Decimal:
        return sum((w.kwoty.get("k_17", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_18(self) -> Decimal:
        return sum((w.kwoty.get("k_18", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_19(self) -> Decimal:
        return sum((w.kwoty.get("k_19", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_20(self) -> Decimal:
        return sum((w.kwoty.get("k_20", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_11(self) -> Decimal:
        return sum((w.kwoty.get("k_11", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_12(self) -> Decimal:
        return sum((w.kwoty.get("k_12", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_21(self) -> Decimal:
        return sum((w.kwoty.get("k_21", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_22(self) -> Decimal:
        return sum((w.kwoty.get("k_22", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_27(self) -> Decimal:
        return sum((w.kwoty.get("k_27", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_28(self) -> Decimal:
        return sum((w.kwoty.get("k_28", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_29(self) -> Decimal:
        return sum((w.kwoty.get("k_29", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def k_30(self) -> Decimal:
        return sum((w.kwoty.get("k_30", _ZERO) for w in self.sprzedaz), _ZERO)

    @property
    def podatek_nalezny(self) -> Decimal:
        """SprzedazCtrl/PodatekNalezny — "suma kwot z K_16, K_18, K_20, K_24,
        K_26, K_28, K_30, K_32, K_33 i K_34 pomniejszona o kwotę z K_35, K_36 i
        K_360" — u nas K_16+K_18+K_20+K_28+K_30 (import usług), reszta zawsze 0."""
        return self.k_16 + self.k_18 + self.k_20 + self.k_28 + self.k_30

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
    def podatek_naliczony(self) -> Decimal:
        """ZakupCtrl/PodatekNaliczony — suma K_41,K_43 (u nas: bez
        K_44-K_47, zawsze 0 — brak korekt)."""
        return self.k_41 + self.k_43

    # --- Deklaracja: P_10..P_69 (tylko pola relevantne dla naszego
    # scenariusza — sprzedaż/zakup wyłącznie krajowe) ---
    #
    # Pola P_xx odpowiadające K_xx to sumy ewidencji zaokrąglone do złotego
    # (`pole_deklaracji`). Pola łączne P_37, P_38 i P_48 to według XSD i
    # broszury MF (2026, tabela pozycji szczegółowych) „Suma kwot z P_...”,
    # czyli suma TYCH zaokrąglonych pól, a P_51 = P_38 - P_48. Zaokrąglenie
    # groszowej sumy ewidencji dawałoby np. P_37 4599 przy polach 3000 + 60 + 1540
    # i P_51 688 przy P_38 1226 i P_48 539.

    @property
    def p_37_suma_podstaw(self) -> Decimal:
        """"Łączna wysokość podstawy opodatkowania. Suma kwot z P_10, P_11,
        P_13, P_15, P_17, P_19, P_21, P_22, P_23, P_25, P_27, P_29, P_31"
        — u nas P_10(=k_10)+P_11(=k_11)+P_13(=k_13)+P_15(=k_15)+P_17(=k_17)
        +P_19(=k_19)+P_21(=k_21)+P_22(=k_22)+P_27(=k_27)+P_29(=k_29) (import
        usług), reszta zawsze 0. Każde pole w pełnych złotych."""
        return sum(
            (
                pole_deklaracji(k)
                for k in (
                    self.k_10, self.k_11, self.k_13, self.k_15, self.k_17, self.k_19,
                    self.k_21, self.k_22, self.k_27, self.k_29,
                )
            ),
            _ZERO,
        )

    @property
    def p_38_podatek_nalezny(self) -> Decimal:
        """"Łączna wysokość podatku należnego. Suma kwot z P_16, P_18, P_20,
        [...] pomniejszona o kwotę z P_35, P_36 i P_360" — u nas suma
        P_16(=k_16)+P_18(=k_18)+P_20(=k_20)+P_28(=k_28)+P_30(=k_30), reszta
        zawsze 0. Każde pole w pełnych złotych."""
        return sum(
            (pole_deklaracji(k) for k in (self.k_16, self.k_18, self.k_20, self.k_28, self.k_30)),
            _ZERO,
        )

    @property
    def p_48_podatek_naliczony(self) -> Decimal:
        """"Suma kwot z P_39, P_41, P_43, P_44, P_45, P_46 i P_47" — u nas
        P_39(nadwyżka z poprzedniej) + P_41(=k_41) + P_43(=k_43). Każde pole w
        pełnych złotych."""
        return sum(
            (pole_deklaracji(k) for k in (self.p_39_nadwyzka_z_poprzedniej, self.k_41, self.k_43)),
            _ZERO,
        )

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
    def p_62_do_przeniesienia(self) -> Decimal:
        """"Od kwoty wykazanej w P_53 należy odjąć kwotę z P_54." — P_54
        (zwrot na rachunek bankowy) zawsze 0: program nie wnioskuje o
        zwrot, cała nadwyżka idzie do przeniesienia na kolejny okres."""
        return self.p_53_nadwyzka_naliczonego


def _dec(wartosc: object) -> Decimal:
    if wartosc is None:
        return _ZERO
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


#: K_12 (art. 100 ust. 1 pkt 4) jest pozycją „w tym” względem K_11 (wniosek z sumy P_37,
#: do potwierdzenia objaśnieniami MF): P_37 i podgląd
#: sumują K_11, a nie K_12 (XSD: P_37 = suma P_10, P_11, P_13, … bez P_12).
_KOLUMNY_SPRZEDAZ_K = (
    "k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20",
    "k_21", "k_22",
)
_KOLUMNY_IMPORT_USLUG_K = ("k_27", "k_28", "k_29", "k_30")
_KOLUMNY_ZAKUP_K = ("k_40", "k_41", "k_42", "k_43")
_GTU_POLA = tuple(f"gtu_{i:02d}" for i in range(1, 14))


def _poprzedni_okres(okres: str) -> str:
    rok, miesiac = (int(x) for x in okres.split("-"))
    if miesiac == 1:
        return f"{rok - 1}-12"
    return f"{rok}-{miesiac - 1:02d}"


def _kod_kraju_tin_sprzedaz(rodzaj_id: str, kod_kraju: str) -> str | None:
    """`KodKrajuNadaniaTIN` nabywcy sprzedaży. Tylko numer VAT UE niesie kod kraju
    nadania (prefiks VAT UE, czyli EL dla Grecji, bo schema wyklucza GR). Nabywca
    krajowy ma NIP bez kodu, a numer spoza UE nie ma kodu kraju w konwencji
    zakupu (`rejestr_vat.import_uslug`), więc element się pomija."""
    if rodzaj_id != "vat_ue":
        return None
    return prefiks_vat_ue(kod_kraju)


def zbierz(conn: sqlite3.Connection, okres: str) -> DaneOkresuJPK:
    """Zbiera wszystkie wiersze `rejestr_vat_sprzedaz`/`rejestr_vat_zakup`
    danego okresu ('YYYY-MM') i P_39 (nadwyżka z poprzedniej deklaracji —
    P_62 zapisany dla poprzedniego okresu w `jpk_v7m_deklaracja`, 0 gdy
    brak wcześniejszej deklaracji)."""
    conn.row_factory = sqlite3.Row

    # Kod kraju nabywcy i rodzaj identyfikatora są na fakturze, nie w rejestrze.
    wiersze_sprzedaz = conn.execute(
        "SELECT w.*, f.nabywca_kod_kraju, f.nabywca_rodzaj_id "
        "FROM rejestr_vat_sprzedaz w "
        "LEFT JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id "
        "WHERE w.okres = ? ORDER BY w.faktura_sprzedazy_id",
        (okres,),
    ).fetchall()
    sprzedaz = []
    for lp, w in enumerate(wiersze_sprzedaz, start=1):
        kwoty = {k: _dec(w[k]) for k in _KOLUMNY_SPRZEDAZ_K if w[k] is not None}
        gtu = tuple(kod[-2:] for kod in _GTU_POLA if w[kod] == 1)
        sprzedaz.append(
            WierszSprzedazy(
                lp=lp,
                nr_kontrahenta=w["nr_kontrahenta"],
                nazwa_kontrahenta=w["nazwa_kontrahenta"],
                dowod_sprzedazy=w["dowod_sprzedazy"],
                data_wystawienia=w["data_wystawienia"],
                data_sprzedazy=w["data_sprzedazy"],
                nr_ksef=w["nr_ksef"],
                typ_dokumentu=w["typ_dokumentu"],
                gtu=gtu,
                tp=bool(w["tp"]),
                kwoty=kwoty,
                kod_kraju_tin=_kod_kraju_tin_sprzedaz(
                    w["nabywca_rodzaj_id"], w["nabywca_kod_kraju"]
                ),
            )
        )

    # Import usług (migracja 0050): strona sprzedażowa to SprzedazWiersz z
    # K_27/K_28 albo K_29/K_30. Wiersze idą po krajowych, numeracja ciągła.
    wiersze_import = conn.execute(
        "SELECT * FROM rejestr_vat_import_uslug WHERE okres = ? ORDER BY faktura_zakupu_id",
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
                bfk=True,
            )
        )

    # Faktury zakupu BEZ prawa do odliczenia nie wchodzą do ewidencji JPK
    # (rejestr_vat/README.md — brak podstawy do wykazania K_40-K_43).
    wiersze_zakup = conn.execute(
        "SELECT * FROM rejestr_vat_zakup WHERE okres = ? AND prawo_do_odliczenia != 'brak' "
        "ORDER BY faktura_zakupu_id",
        (okres,),
    ).fetchall()
    zakup = []
    for lp, w in enumerate(wiersze_zakup, start=1):
        kwoty = {k: _dec(w[k]) for k in _KOLUMNY_ZAKUP_K if w[k] is not None}
        zakup.append(
            WierszZakupu(
                lp=lp,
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
                bfk=bool(w["bfk"]),
            )
        )

    poprzedni = conn.execute(
        "SELECT p_62_do_przeniesienia FROM jpk_v7m_deklaracja WHERE okres = ?",
        (_poprzedni_okres(okres),),
    ).fetchone()
    p_39 = _dec(poprzedni["p_62_do_przeniesienia"]) if poprzedni is not None else _ZERO

    # Korekta (CelZlozenia 2): za okres istnieje złożenie JPK_V7M przyjęte przez
    # urząd (UPO) — z toru programu (`jpk_v7m_wysylka`, środowisko prod) albo
    # odnotowane ręcznie (`zlozenia dodaj --kanal inny --rodzaj JPK_V7M`). Ten sam
    # warunek na rodzaj co w `uslugi.zaleglosci`. Okres bez złożenia to złożenie
    # pierwotne (1).
    zlozone = conn.execute(
        "SELECT 1 FROM v_zlozenie WHERE (kanal = 'jpk_v7m' OR rodzaj = 'JPK_V7M') "
        "AND okres = ? AND status = 'przyjete' LIMIT 1",
        (okres,),
    ).fetchone()

    return DaneOkresuJPK(
        okres=okres,
        sprzedaz=tuple(sprzedaz),
        zakup=tuple(zakup),
        p_39_nadwyzka_z_poprzedniej=p_39,
        cel_zlozenia=2 if zlozone is not None else 1,
    )
